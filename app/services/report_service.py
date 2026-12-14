from datetime import date, timedelta
import logging
import psycopg2.extras
from app.db.database import get_conn
from app.services import hide_service, settings_service

logger = logging.getLogger(__name__)


def _mixed_ar_payment_splits(by_invoice, batch_amount):
    amounts = {}
    alternatives = {}
    for invoice, posting in by_invoice.items():
        options = sorted({round(posting[field] * 100) for field in ('final', 'partial') if posting[field] > 0})
        if not options:
            return {}
        amounts[invoice] = options[0]
        if len(options) == 2:
            alternatives[invoice] = options[1] - options[0]

    remaining = round(batch_amount * 100) - sum(amounts.values())
    if not 0 <= remaining <= sum(alternatives.values()):
        return {}

    # Track which invoices need their larger amount. None marks a subtotal with multiple allocations.
    paths = {0: ()}
    for invoice, difference in alternatives.items():
        for subtotal, path in list(paths.items()):
            adjusted = subtotal + difference
            if adjusted <= remaining:
                paths[adjusted] = None if adjusted in paths or path is None else (*path, invoice)
        if remaining in paths and paths[remaining] is None:
            return {}
        # shortcut: Bound work on request paths. Review the logged batch if the search is exhausted.
        if len(paths) > 10_000:
            return {}

    chosen = paths.get(remaining)
    if chosen is None:
        return {}
    for invoice in chosen:
        amounts[invoice] += alternatives[invoice]
    return {invoice: amount / 100 for invoice, amount in amounts.items()}


def get_report_data(target_date=None):
    if target_date is None:
        target_date = date.today()
    
    settings = settings_service.load_settings()
    excluded_accounts = settings.get("excluded_paid_accounts", [])
    
    conn = get_conn()
    cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    # Fetch hidden invoices for the target date
    hidden_list = hide_service.get_hidden_invoices_by_date(target_date)

    # 1. New Today (Invoices created today)
    cur.execute("""
        SELECT ib.invoicenumber, ib.name as job_name, ib.grandtotal, ib.ordereddate, ib.wanteddate, 
               pl.name as status,
               TRIM(CONCAT(p.firstname, ' ', p.lastname)) as contact_name,
               TRIM(a.title) as account_name,
               hs.name as hold_name
        FROM invoicebase ib
        JOIN invoice i ON ib.id = i.id
        LEFT JOIN contact c ON ib.contact_id = c.id
        LEFT JOIN party p ON c.id = p.id
        LEFT JOIN account a ON ib.account_id = a.id
        LEFT JOIN productionlocations pl ON ib.documentlocation_id = pl.id
        LEFT JOIN holdstate hs ON ib.holdstate_id = hs.id AND hs.isdeleted = false
        WHERE DATE(ib.ordereddate) = %s AND ib.isdeleted = false AND ib.voided = false
        ORDER BY ib.invoicenumber DESC
    """, (target_date,))
    new_today = cur.fetchall()

    # 2. In Progress (not ready, still pending, and not a new invoice today)
    cur.execute("""
        SELECT ib.invoicenumber, ib.name as job_name, ib.grandtotal, ib.ordereddate, ib.wanteddate, 
               pl.name as status,
               TRIM(CONCAT(p.firstname, ' ', p.lastname)) as contact_name,
               TRIM(a.title) as account_name,
               hs.name as hold_name
        FROM invoicebase ib
        JOIN invoice i ON ib.id = i.id
        LEFT JOIN contact c ON ib.contact_id = c.id
        LEFT JOIN party p ON c.id = p.id
        LEFT JOIN account a ON ib.account_id = a.id
        LEFT JOIN productionlocations pl ON ib.documentlocation_id = pl.id
        LEFT JOIN holdstate hs ON ib.holdstate_id = hs.id AND hs.isdeleted = false
        WHERE ib.onpendinglist = true 
        AND COALESCE(ib.readytopickup, false) = false
        AND (pl.name IS NULL OR pl.name NOT IN ('Ready for Pickup', 'Ready for Delivery', 'Shipping', 'Complete'))
        AND DATE(ib.ordereddate) < %s
        AND ib.isdeleted = false AND ib.voided = false
        ORDER BY ib.wanteddate ASC
    """, (target_date,))
    in_progress = cur.fetchall()

    # 3. Ready for Pickup (Limit to 10 days before target_date)
    pickup_limit_date = target_date - timedelta(days=10)
    cur.execute("""
        SELECT ib.invoicenumber, ib.name as job_name, ib.grandtotal, ib.ordereddate, ib.wanteddate, 
               pl.name as status,
               TRIM(CONCAT(p.firstname, ' ', p.lastname)) as contact_name,
               TRIM(a.title) as account_name,
               hs.name as hold_name
        FROM invoicebase ib
        JOIN invoice i ON ib.id = i.id
        LEFT JOIN contact c ON ib.contact_id = c.id
        LEFT JOIN party p ON c.id = p.id
        LEFT JOIN account a ON ib.account_id = a.id
        LEFT JOIN productionlocations pl ON ib.documentlocation_id = pl.id
        LEFT JOIN holdstate hs ON ib.holdstate_id = hs.id AND hs.isdeleted = false
        WHERE ib.onpendinglist = true
        AND (
            COALESCE(ib.readytopickup, false) = true
            OR pl.name IN ('Ready for Pickup', 'Ready for Delivery', 'Complete')
        )
        AND DATE(ib.ordereddate) >= %s
        AND DATE(ib.ordereddate) <= %s
        AND ib.isdeleted = false AND ib.voided = false
        ORDER BY ib.wanteddate ASC
    """, (pickup_limit_date, target_date))
    ready = cur.fetchall()

    # 4. Picked Up / Delivered Today (Completed Today)
    cur.execute("""
        SELECT ib.invoicenumber, ib.name as job_name, ib.grandtotal, ib.ordereddate, ib.wanteddate, 
               ib.offpendingdate, ib.pickupdate, ib.locationchangedate,
               pl.name as status,
               TRIM(CONCAT(p.firstname, ' ', p.lastname)) as contact_name,
               TRIM(a.title) as account_name,
               hs.name as hold_name
        FROM invoicebase ib
        JOIN invoice i ON ib.id = i.id
        LEFT JOIN contact c ON ib.contact_id = c.id
        LEFT JOIN party p ON c.id = p.id
        LEFT JOIN account a ON ib.account_id = a.id
        LEFT JOIN productionlocations pl ON ib.documentlocation_id = pl.id
        LEFT JOIN holdstate hs ON ib.holdstate_id = hs.id AND hs.isdeleted = false
        WHERE ib.isdeleted = false AND ib.voided = false
        AND (
            DATE(ib.pickupdate) = %s 
            OR (ib.onpendinglist = false AND DATE(ib.offpendingdate) = %s)
            OR (pl.name = 'Shipping' AND DATE(ib.locationchangedate) = %s)
            OR (pl.name = 'Complete' AND DATE(ib.locationchangedate) = %s)
        )
        ORDER BY ib.invoicenumber DESC
    """, (target_date, target_date, target_date, target_date))
    picked_up = cur.fetchall()

    # 5. Paid Today (Aggregate direct payments + Parse consolidated AR payments)
    cur.execute(f"""
        SELECT 
            ah.id as history_id,
            ah.invoicenumber, 
            ah.name as record_name,
            ah.recordtype,
            ah.posteddate as history_posteddate,
            COALESCE(ah.finalpaypaymethod, ah.partialpaypaymethod, tdr.paymode) as pay_method,
            CASE 
                WHEN ah.recordtype = '1' THEN ah.total 
                WHEN ah.recordtype = '8' THEN -ABS(ah.total)
                ELSE ABS(ah.total) 
            END as transaction_amount,
            ib.name as job_name, 
            ib.ordereddate,
            ib.wanteddate,
            ib.offpendingdate,
            ib.grandtotal,
            ib.account_id,
            TRIM(CONCAT(p_con.firstname, ' ', p_con.lastname)) as contact_name,
            TRIM(a.title) as account_name,
            -- Indicators for aggregation
            CASE WHEN ah.recordtype = '7' THEN 1 ELSE 0 END as is_deposit,
            CASE WHEN ah.recordtype = '2' THEN 1 ELSE 0 END as is_payment,
            CASE WHEN ah.recordtype = '1' THEN 1 ELSE 0 END as is_job_posted
        FROM accounthistorydata ah
        LEFT JOIN LATERAL (
            SELECT paymode FROM tapedepositrecord
            WHERE invoicenumber = ah.invoicenumber AND isdeleted = false
            AND ((ah.recordtype = '7' AND isdeposittake = true)
              OR (ah.recordtype = '8' AND isdepositreturned = true))
            ORDER BY ABS(id - ah.id) LIMIT 1
        ) tdr ON true
        LEFT JOIN invoicebase ib ON ah.invoicenumber = ib.invoicenumber AND ib.isdeleted = false AND ib.voided = false
            AND EXISTS (SELECT 1 FROM invoice i WHERE i.id = ib.id)
        LEFT JOIN contact c ON ib.contact_id = c.id
        LEFT JOIN party p_con ON c.id = p_con.id
        LEFT JOIN account a ON ib.account_id = a.id
        WHERE ah.isdeleted = false
        AND ah.recordtype IN ('1', '2', '7', '8')
        AND COALESCE(ah.finalpaypaymethod, ah.partialpaypaymethod, tdr.paymode, '') != 'Charge'
        AND DATE(ah.posteddate) = %s
        ORDER BY ah.posteddate DESC, ah.recordtype DESC
    """, (target_date,))
    raw_paid = cur.fetchall()

    cur.close()
    conn.close()

    def process_rows(rows):
        res = []
        for r in rows:
            if str(r.get('invoicenumber')) in hidden_list:
                continue
            d = dict(r)

            if not d.get("pickupdate") and d.get("locationchangedate"):
                d["pickupdate"] = d["locationchangedate"]

            total = round(float(d.get("grandtotal", 0) or 0), 2)
            acc = (d.get("account_name") or "").strip()
            con = (d.get("contact_name") or "").strip()
            
            d["account_display"] = acc if acc else con
            d["contact_display"] = con if acc else ""
            res.append(d)
        return res

    import re
    def process_paid_rows(rows):
        aggregated = {}
        
        conn_detail = get_conn()
        cur_detail = conn_detail.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

        def money(value):
            return round(float(value or 0), 2)

        def close_money(left, right):
            return abs(money(left) - money(right)) <= 0.01

        def get_ar_payment_splits(inv_nums, batch_amount, *, batch_posteddate=None):
            if not inv_nums:
                return {}

            placeholders = ",".join(["%s"] * len(inv_nums))
            cur_detail.execute(f"""
                SELECT invoicenumber, total, partialpaytotal, finalpaytotal, posteddate
                FROM accounthistorydata
                WHERE isdeleted = false
                AND recordtype = '1'
                AND invoicenumber IN ({placeholders})
            """, tuple(inv_nums))

            posting_rows = cur_detail.fetchall()
            by_invoice = {}
            for row in posting_rows:
                by_invoice[str(row["invoicenumber"])] = {
                    "total": money(row.get("total")),
                    "partial": money(row.get("partialpaytotal")),
                    "final": money(row.get("finalpaytotal")),
                }

            if len(inv_nums) == 1:
                return {inv_nums[0]: money(batch_amount)}

            for field in ("final", "partial", "total"):
                splits = {inv: by_invoice.get(inv, {}).get(field, 0) for inv in inv_nums}
                split_total = sum(splits[inv] for inv in inv_nums)
                if batch_posteddate is None:
                    matches = close_money(split_total, batch_amount)
                else:
                    matches = money(split_total) == money(batch_amount)
                if matches:
                    return splits

            if (
                batch_posteddate is not None
                and len(posting_rows) == len(inv_nums) == len(by_invoice)
                and all(row["posteddate"] and row["posteddate"] <= batch_posteddate for row in posting_rows)
            ):
                return _mixed_ar_payment_splits(by_invoice, batch_amount)
            return {}

        def history_position(row):
            return (row.get("history_posteddate"), int(row.get("history_id") or 0))

        def customer_key(row):
            account_name = str(row.get("account_name") or "").strip().casefold()
            contact_name = str(row.get("contact_name") or "").strip().casefold()
            if account_name:
                return ("display", account_name, contact_name)
            if row.get("account_id") is not None:
                return ("id", row["account_id"])
            return None

        def get_linked_plain_payment_splits(payment_row):
            """Recognize a PrintSmith batch stored as plain Payment on one invoice."""
            if str(payment_row.get("recordtype")) != "2":
                return {}
            if str(payment_row.get("record_name") or "").strip().lower() != "payment":
                return {}
            if not payment_row.get("invoicenumber"):
                return {}

            payment_customer = customer_key(payment_row)
            if payment_customer is None:
                return {}
            payment_position = history_position(payment_row)
            prior_payment_positions = [
                history_position(row)
                for row in rows
                if str(row.get("recordtype")) == "2"
                and customer_key(row) == payment_customer
                and history_position(row) < payment_position
            ]
            lower_bound = max(prior_payment_positions) if prior_payment_positions else None
            payment_method = str(payment_row.get("pay_method") or "").strip()

            candidates = []
            for row in rows:
                if str(row.get("recordtype")) != "1" or customer_key(row) != payment_customer:
                    continue

                position = history_position(row)
                if position > payment_position or (lower_bound and position <= lower_bound):
                    continue

                candidate_method = str(row.get("pay_method") or "").strip()
                if payment_method and candidate_method and candidate_method != payment_method:
                    continue

                inv = str(row.get("invoicenumber") or "").strip()
                if inv and inv not in candidates:
                    candidates.append(inv)

            linked_invoice = str(payment_row["invoicenumber"])
            if len(candidates) < 2 or linked_invoice not in candidates:
                return {}

            splits = get_ar_payment_splits(
                candidates,
                abs(float(payment_row.get("transaction_amount") or 0)),
            )
            if len(splits) != len(candidates):
                return {}
            return splits

        def get_linked_multi_payment_batches():
            """Recognize one posting batch represented by multiple plain payments."""
            payment_groups = {}
            for row in rows:
                if str(row.get("recordtype")) != "2":
                    continue
                if str(row.get("record_name") or "").strip().lower() != "payment":
                    continue
                if not row.get("invoicenumber") or customer_key(row) is None:
                    continue

                group_key = (customer_key(row), row.get("history_posteddate"))
                payment_groups.setdefault(group_key, []).append(row)

            batches = {}
            member_history_ids = set()
            for (group_customer, group_posteddate), payment_rows in payment_groups.items():
                if len(payment_rows) < 2:
                    continue

                posted_rows = [
                    row
                    for row in rows
                    if str(row.get("recordtype")) == "1"
                    and customer_key(row) == group_customer
                    and row.get("history_posteddate") == group_posteddate
                    and row.get("invoicenumber")
                ]

                posted_amounts = {}
                for row in posted_rows:
                    inv = str(row["invoicenumber"])
                    if inv in posted_amounts:
                        posted_amounts = {}
                        break
                    posted_amounts[inv] = money(row.get("transaction_amount"))

                linked_invoices = {
                    str(row["invoicenumber"])
                    for row in payment_rows
                }
                payment_total = sum(
                    money(row.get("transaction_amount"))
                    for row in payment_rows
                )
                posted_total = sum(posted_amounts.values())

                if (
                    len(posted_amounts) < 2
                    or not linked_invoices.issubset(posted_amounts)
                    or any(amount <= 0 for amount in posted_amounts.values())
                    or not close_money(posted_total, payment_total)
                ):
                    continue

                leader = max(payment_rows, key=history_position)
                leader_id = int(leader.get("history_id") or 0)
                batches[leader_id] = posted_amounts
                member_history_ids.update(
                    int(row.get("history_id") or 0)
                    for row in payment_rows
                )

            return batches, member_history_ids

        multi_payment_batches, multi_payment_members = get_linked_multi_payment_batches()

        for r in rows:
            inv_nums = []
            is_generic_ar = False
            is_linked_batch = False
            is_multi_payment_batch = False
            ar_payment_splits = {}
            history_id = int(r.get("history_id") or 0)
            if history_id in multi_payment_members:
                ar_payment_splits = multi_payment_batches.get(history_id, {})
                if not ar_payment_splits:
                    continue
                inv_nums = list(ar_payment_splits)
                is_linked_batch = True
                is_multi_payment_batch = True

            if not inv_nums and r.get("invoicenumber"):
                ar_payment_splits = get_linked_plain_payment_splits(r)
                if ar_payment_splits:
                    inv_nums = list(ar_payment_splits)
                    is_linked_batch = True
                else:
                    inv_nums.append(str(r["invoicenumber"]))
            elif not inv_nums:
                match = re.search(r"Payment\((.*?)\)", str(r.get("record_name") or ""))
                if match:
                    inv_nums = [n.strip() for n in match.group(1).split(",")]
                    is_generic_ar = True
            
            if not inv_nums: continue
            pay_method = (r.get("pay_method") or "N/A").strip()
            if is_generic_ar:
                batch_amount = abs(float(r.get("transaction_amount") or 0))
                ar_payment_splits = get_ar_payment_splits(
                    inv_nums, batch_amount, batch_posteddate=r["history_posteddate"],
                )
                if not ar_payment_splits and r.get("is_payment"):
                    logger.warning(
                        "Unreconciled AR payment on %s (PrintSmith history ID %s, amount %.2f)",
                        target_date, history_id, batch_amount,
                    )
            is_split_batch = is_generic_ar or is_linked_batch

            for inv in inv_nums:
                if inv in hidden_list: continue
                if inv not in aggregated:
                    cur_detail.execute(f"""
                        SELECT ib.name, ib.ordereddate, ib.wanteddate, ib.offpendingdate,
                               ib.grandtotal,
                               TRIM(a.title) as account_name, 
                               TRIM(CONCAT(p.firstname, ' ', p.lastname)) as contact_name
                        FROM invoicebase ib
                        JOIN invoice i ON ib.id = i.id
                        LEFT JOIN account a ON ib.account_id = a.id
                        LEFT JOIN contact c ON ib.contact_id = c.id
                        LEFT JOIN party p ON c.id = p.id
                        WHERE ib.invoicenumber = %s AND ib.isdeleted = false AND ib.voided = false
                        LIMIT 1
                    """, (inv,))
                    det = cur_detail.fetchone()
                    if not det:
                        continue
                    
                    job_name = det["name"]
                    acc_disp = det["account_name"] or det["contact_name"]
                    con_disp = det["contact_name"] if det["account_name"] else ""
                    
                    aggregated[inv] = {
                        "invoicenumber": inv,
                        "job_name": job_name,
                        "ordereddate": det["ordereddate"],
                        "wanteddate": det["wanteddate"],
                        "offpendingdate": det["offpendingdate"],
                        "grandtotal": 0,
                        "invoice_total": float(det["grandtotal"] or 0),
                        "account_display": acc_disp.strip(),
                        "contact_display": con_disp.strip(),
                        "is_deposit": 0,
                        "is_payment": 0,
                        "is_job_posted": 0,
                        "is_ar": False,
                        "pay_methods": set()
                    }
                
                if is_generic_ar: aggregated[inv]["is_ar"] = True
                if r.get("is_deposit"): aggregated[inv]["is_deposit"] = 1
                if r.get("is_payment"): aggregated[inv]["is_payment"] = 1
                if r.get("is_job_posted"): aggregated[inv]["is_job_posted"] = 1
                if pay_method and pay_method != "N/A" and not is_multi_payment_batch:
                    aggregated[inv]["pay_methods"].add(pay_method)

                if r.get("is_job_posted"):
                    continue
                elif is_split_batch:
                    split_amount = ar_payment_splits.get(inv)
                    if split_amount is not None:
                        aggregated[inv]["grandtotal"] += split_amount
                    elif len(inv_nums) == 1:
                        aggregated[inv]["grandtotal"] += abs(float(r["transaction_amount"] or 0))
                else:
                    aggregated[inv]["grandtotal"] += float(r["transaction_amount"] or 0)

        res = []
        target_date_str = str(target_date)
        for inv, d in aggregated.items():
            if d.get("account_display") in excluded_accounts: continue

            cur_detail.execute("SELECT SUM(totalpay) FROM tapeinvoicepayrecord WHERE invoicenumber = %s AND isdeleted = false", (inv,))
            tip = float(cur_detail.fetchone()['sum'] or 0)
            cur_detail.execute("SELECT SUM(totaldeposits) FROM tapedepositappliedrecord WHERE invoicenumber = %s AND isdeleted = false", (inv,))
            tda = float(cur_detail.fetchone()['sum'] or 0)
            cur_detail.execute("SELECT SUM(amountpaid) FROM tapesalerecord WHERE invoicenumber = %s AND isdeleted = false AND paymode != 'Charge'", (inv,))
            tsr = float(cur_detail.fetchone()['sum'] or 0)
            
            total_paid_ever = tip + tda + tsr
            grand_total = d["invoice_total"]
            display_balance = max(0, grand_total - total_paid_ever)
            is_partial = display_balance > 0.01 and total_paid_ever > 0
            
            d["current_balance"] = display_balance
            d["is_partial"] = is_partial

            # --- Check if there was actual money moved TODAY ---
            # We don't want to show an invoice in "Paid Today" if the only thing that happened today was posting,
            # and it was already fully paid via a deposit on a PREVIOUS day.
            actual_payment_today = d.get("is_payment", 0) > 0 or d.get("is_deposit", 0) > 0
            if not actual_payment_today:
                continue

            is_finalized_today = False
            if d.get("offpendingdate"):
                post_date = d["offpendingdate"]
                post_date_str = post_date.strftime('%Y-%m-%d') if hasattr(post_date, 'strftime') else str(post_date).split('T')[0]
                if post_date_str == target_date_str: is_finalized_today = True

            if d.get("is_ar"): d["transaction_type"] = "AR PAYMENT"
            elif d.get("is_payment") or is_finalized_today: d["transaction_type"] = "PAID"
            elif d.get("is_deposit"): d["transaction_type"] = "DEPOSIT"
            else: d["transaction_type"] = "PAID"
            
            d["pay_method_display"] = ", ".join(sorted([m for m in d["pay_methods"] if m and m not in ("N/A", "Deposit")]))
            if not d["pay_method_display"]: d["pay_method_display"] = "N/A"
            res.append(d)

        cur_detail.close()
        conn_detail.close()
        return sorted(res, key=lambda x: x["invoicenumber"], reverse=True)

    return {
        "date": str(target_date),
        "new_today": process_rows(new_today),
        "in_progress": process_rows(in_progress),
        "ready": process_rows(ready),
        "picked_up": process_rows(picked_up),
        "paid": process_paid_rows(raw_paid)
    }

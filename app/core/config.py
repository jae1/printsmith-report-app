import os


DB_CONFIG = {
    "host": os.environ.get("PRINTSMITH_DB_HOST") or "192.168.1.52",
    "port": 5432,
    "dbname": "printsmith_db",
    "user": "postgres",
    "password": ""
}

# Email Configuration
SMTP_CONFIG = {
    "host": "smtp.gmail.com",
    "port": 587,
    "user": "contact@overnightprintingseattle.com",
    "to_email": "7904001@gmail.com"
}


def get_mail_password():
    password = os.environ.get("PRINTSMITH_SMTP_PASSWORD", "").strip()
    if not password:
        raise RuntimeError("Set PRINTSMITH_SMTP_PASSWORD to enable email and receipt sync.")
    return password

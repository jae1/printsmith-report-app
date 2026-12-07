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
    "password": "hoeb ckia llon mfok", # Google Workspace App Password
    "to_email": "7904001@gmail.com"
}

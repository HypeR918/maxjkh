import os
from urllib.parse import quote_plus
import pandas as pd
from openpyxl import Workbook
from sqlalchemy import create_engine
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders
import smtplib
from dotenv import load_dotenv


load_dotenv()


def _get_required_env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def _get_int_env(name: str) -> int:
    value = _get_required_env(name)
    try:
        return int(value)
    except ValueError as exc:
        raise RuntimeError(f"Environment variable {name} must be an integer") from exc


def _build_database_url() -> str:
    db_user = _get_required_env("DB_USER")
    db_password = _get_required_env("DB_PASSWORD")
    db_host = _get_required_env("DB_HOST")
    db_port = _get_required_env("DB_PORT")
    db_name = _get_required_env("DB_NAME")
    db_password_quoted = quote_plus(db_password)
    return f"postgresql://{db_user}:{db_password_quoted}@{db_host}:{db_port}/{db_name}"


TABLES_TO_EXPORT = [
    "chats",
    "messages",
    "channels",
    "users",
    "channel_users"
]

def fetch_data_from_postgresql():
    try:
        engine = create_engine(
            _build_database_url(),
            client_encoding='utf8'
        )
                
        tables_data = {}
        
        for table in TABLES_TO_EXPORT:
            try:
                query = f"SELECT * FROM {table} ORDER BY id ASC"
                df = pd.read_sql_query(query, engine)
                tables_data[table] = df
                print(f"Данные из {table} загружены.")
            except Exception as e:
                print(f"Ошибка при загрузке {table}: {e}")
                tables_data[table] = pd.DataFrame()
        
        return tables_data
    
    except Exception as e:
        print(f"Ошибка подключения к БД: {e}")
        return {}
def save_to_excel_multiple_sheets(tables_data, filename="report.xlsx"):
    """Сохраняет словарь DataFrames в Excel с отдельными листами."""
    with pd.ExcelWriter(filename, engine="openpyxl") as writer:
        for sheet_name, df in tables_data.items():
            safe_name = sheet_name[:31]
            df.to_excel(writer, sheet_name=safe_name, index=False)
    print(f"Данные сохранены в {filename}")

def send_email_with_attachment(filename):
    email_from = _get_required_env("EMAIL")
    recipient_email = _get_required_env("RECIPIENT_EMAIL")

    msg = MIMEMultipart()
    msg["From"] = email_from
    msg["To"] = recipient_email
    msg["Subject"] = "Выгрузка данных из БД"

    body = "Приложен отчёт за всё время."
    msg.attach(MIMEText(body, "plain"))


    try:
        with open(filename, "rb") as attachment:
            part = MIMEBase("application", "octet-stream")
            part.set_payload(attachment.read())
            encoders.encode_base64(part)
            part.add_header(
                "Content-Disposition",
                f"attachment; filename= {filename}",
            )
            msg.attach(part)
    except Exception as e:
        print(f"Ошибка прикрепления файла: {e}")
        return

    try:
        with smtplib.SMTP_SSL(
            _get_required_env("SMTP_SERVER"),
            _get_int_env("SMTP_PORT"),
            timeout=30
        ) as server:
            server.login(email_from, _get_required_env("EMAIL_PASSWORD"))
            server.sendmail(email_from, recipient_email, msg.as_string())
        
        print("Письмо отправлено!")
                
    except Exception as e:
        print(f"Неожиданная ошибка: {e}")


def export_and_send():
    tables_data = fetch_data_from_postgresql()
    excel_filename = "database_report.xlsx"
    save_to_excel_multiple_sheets(tables_data, excel_filename)
    send_email_with_attachment(excel_filename)

import pandas as pd
import sys
sys.stdout.reconfigure(encoding='utf-8')

from db.database import Database

BACKUP = 'database_report_old.xlsx'
db = Database()

df = pd.read_excel(BACKUP, sheet_name='chats')
added = 0
for _, row in df.iterrows():
    cid = int(row['chat_id'])
    title = str(row['title']) if pd.notna(row['title']) else None
    link = str(row['chat_link']) if pd.notna(row['chat_link']) else None
    bot = bool(row['have_bot'])
    users = int(row['count_of_users']) if pd.notna(row['count_of_users']) else None
    chat_type = str(row['chat_type']) if pd.notna(row['chat_type']) else 'chat'

    db.add_chat(cid, title, chat_type)
    if bot:
        db.bot_in_chat(cid)
    if users:
        db.users_count_in_chat(cid, users, chat_type)
    added += 1
    print(f"  + {cid} | {title}")

print(f"\nИмпортировано чатов: {added}")

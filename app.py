import re
import smtplib
import logging
import time
import gspread
from email.message import EmailMessage
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import pandas as pd
import streamlit as st
from streamlit_gsheets import GSheetsConnection

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

st.set_page_config(page_title="עוזר לו\"ז אישי", page_icon="📅")

# יישור האפליקציה מימין לשמאל (RTL)
st.markdown("""
    <style>
    .stApp { direction: rtl; text-align: right; }
    .stTextInput input, .stChatInput textarea { direction: rtl; text-align: right; }
    </style>
""", unsafe_allow_html=True)

ISRAEL_TZ = ZoneInfo("Asia/Jerusalem")
conn = st.connection("gsheets", type=GSheetsConnection)

# לו"ז שבועי קבוע לפי כתובת אימייל (עדכן כאן את כתובות המייל המדויקות)

DAYS_MAP = {
    "שני": 0, "שלישי": 1, "רביעי": 2, "חמישי": 3,
    "שישי": 4, "שבת": 5, "ראשון": 6
}

if "logged_in_user" not in st.session_state:
    st.session_state.logged_in_user = None
if "messages" not in st.session_state:
    st.session_state.messages = []

def clean_text(text):
    if pd.isna(text):
        return ""
    cleaned = re.sub(r'[\u200e\u200f\u202a-\u202e\u2066-\u2069]', '', str(text))
    return " ".join(cleaned.split())

def clean_email(email):
    return clean_text(email).lower()

def get_all_users_df():
    try:
        df = conn.read(worksheet="users", ttl=30).dropna(how="all")
        if df.empty:
            return pd.DataFrame(columns=["email", "password", "manager"])
        # תמיכה גם אם העמודה בגיליון נקראת email או username
        email_col = "email" if "email" in df.columns else "username"
        df["email"] = df[email_col].apply(clean_email)
        df["password"] = df["password"].apply(lambda x: clean_text(x).removesuffix(".0"))
        if "manager" not in df.columns:
            df["manager"] = False
        return df[["email", "password", "manager"]]
    except Exception:
        logger.exception("Failed to read users worksheet")
        st.error("לא ניתן לקרוא את רשימת המשתמשים כרגע. פעולות שמשנות נתונים נחסמו כדי למנוע אובדן מידע.")
        raise RuntimeError("Users worksheet unavailable")

def is_user_admin(email):
    users_df = get_all_users_df()
    match = users_df[users_df["email"] == clean_email(email)]
    if match.empty:
        return False
    value = clean_text(match.iloc[0]["manager"]).lower()
    return value in {"true", "1", "כן", "yes", "y", "admin", "manager"}

def verify_login(email, password):
    users_df = get_all_users_df()
    match = users_df[(users_df["email"] == email) & (users_df["password"] == password)]
    return not match.empty

def send_password_email(recipient_email):
    users_df = get_all_users_df()
    match = users_df[users_df["email"] == recipient_email]
    if match.empty:
        return False, "❌ כתובת האימייל הזו אינה רשומה במערכת."

    user_password = match.iloc[0]["password"]

    try:
        smtp_user = st.secrets["email"]["sender_email"]
        smtp_pass = st.secrets["email"]["app_password"]
    except Exception:
        return False, "⚠️ שירות שליחת המיילים טרם הוגדר בהגדרות האתר (Secrets)."

    try:
        msg = EmailMessage()
        msg["Subject"] = 'שחזור סיסמה - עוזר לו"ז אישי'
        msg["From"] = smtp_user
        msg["To"] = recipient_email
        msg.set_content(f'שלום,\n\nהסיסמה שלך להתחברות למערכת הלו"ז האישי היא: {user_password}\n\nבברכה,\nמערכת הלו"ז')

        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
            smtp.login(smtp_user, smtp_pass)
            smtp.send_message(msg)
        return True, f"✅ הסיסמה נשלחה לכתובת {recipient_email}! בדוק את תיבת הדואר הנכנס (וגם את תיקיית הספאם)."
    except Exception:
        logger.exception("Password email delivery failed")
        return False, "❌ שליחת המייל נכשלה. נסה שוב מאוחר יותר או פנה למנהל המערכת."

def create_new_user(new_email, new_password):
    users_df = get_all_users_df()
    if new_email in users_df["email"].values:
        return False, f"המשתמש '{new_email}' כבר קיים במערכת."

    new_row = pd.DataFrame([{"email": new_email, "password": new_password, "manager": False}])
    updated_df = pd.concat([users_df, new_row], ignore_index=True)
    conn.update(worksheet="users", data=updated_df)

    try:
        empty_schedule = pd.DataFrame(columns=["date", "time", "description"])
        conn.create(worksheet=new_email, data=empty_schedule)
    except Exception:
        logger.exception("Failed to create schedule worksheet for %s", new_email)
        # החזרת users למצב הקודם כדי לא להשאיר משתמש ללא גיליון.
        try:
            conn.update(worksheet="users", data=users_df)
        except Exception:
            logger.exception("CRITICAL: failed to roll back users worksheet for %s", new_email)
        return False, "יצירת הגיליון האישי נכשלה. בוצע ניסיון לבטל את הוספת המשתמש; בדוק את Google Sheets."

    st.cache_data.clear()
    return True, f"✅ המשתמש '{new_email}' נוסף בהצלחה ונפתח עבורו גיליון אישי!"

def delete_user(email_to_delete):
    users_df = get_all_users_df()
    if email_to_delete not in users_df["email"].values:
        return False, "המשתמש לא נמצא ברשימת המשתמשים."

    schedule_df = None
    recurring_ws = None
    recurring_backup = None
    recurring_changed = False
    schedule_deleted = False
    try:
        # קוראים ושומרים את הנתונים לפני שינוי כלשהו.
        try:
            schedule_df = conn.read(worksheet=email_to_delete, ttl=30).dropna(how="all")
        except Exception:
            logger.exception("Could not read schedule worksheet for %s", email_to_delete)
            return False, "לא ניתן לקרוא את הגיליון האישי. המחיקה בוטלה כדי למנוע אובדן מידע חלקי."

        secrets_cfg = dict(st.secrets["connections"]["gsheets"])
        spreadsheet_ref = secrets_cfg.pop("spreadsheet")
        secrets_cfg.pop("type", None)
        gc = gspread.service_account_from_dict(secrets_cfg)
        # Streamlit GSheets secrets בדרך כלל מכילים URL; אם הוגדר ID בלבד, נשתמש בו כמפתח.
        if str(spreadsheet_ref).startswith(("https://", "http://")):
            spreadsheet = gc.open_by_url(spreadsheet_ref)
        else:
            spreadsheet = gc.open_by_key(str(spreadsheet_ref))

        # מסירים גם אירועים קבועים המשויכים למשתמש, אם הגיליון קיים.
        try:
            recurring_ws = spreadsheet.worksheet("recurring_events")
            recurring_backup = recurring_ws.get_all_values()
            if recurring_backup:
                headers = recurring_backup[0]
                if "email" in headers:
                    email_idx = headers.index("email")
                    kept_rows = [headers] + [
                        row for row in recurring_backup[1:]
                        if len(row) <= email_idx or clean_email(row[email_idx]) != clean_email(email_to_delete)
                    ]
                    if len(kept_rows) != len(recurring_backup):
                        recurring_ws.clear()
                        recurring_ws.update(kept_rows)
                        recurring_changed = True
        except gspread.WorksheetNotFound:
            recurring_ws = None

        # מוחקים את הגיליון האישי.
        try:
            worksheet = spreadsheet.worksheet(email_to_delete)
            spreadsheet.del_worksheet(worksheet)
            schedule_deleted = True
        except gspread.WorksheetNotFound:
            pass

        # מסירים את המשתמש מהרשימה רק לאחר מחיקת הנתונים.
        updated_df = users_df[users_df["email"] != email_to_delete]
        try:
            conn.update(worksheet="users", data=updated_df)
        except Exception:
            logger.exception("Failed to update users worksheet after deleting data for %s", email_to_delete)
            raise RuntimeError("Could not update users worksheet")

        st.cache_data.clear()
        return True, f"🗑️ המשתמש '{email_to_delete}', הגיליון האישי שלו והאירועים הקבועים המשויכים אליו נמחקו."

    except Exception:
        logger.exception("User deletion failed for %s; attempting rollback", email_to_delete)
        # ניסיון שחזור כדי לא להשאיר מחיקה חלקית במקרה של כשל.
        if schedule_deleted and schedule_df is not None:
            try:
                conn.create(worksheet=email_to_delete, data=schedule_df)
            except Exception:
                logger.exception("CRITICAL: failed to restore schedule worksheet for %s", email_to_delete)
        if recurring_changed and recurring_ws is not None and recurring_backup is not None:
            try:
                recurring_ws.clear()
                recurring_ws.update(recurring_backup)
            except Exception:
                logger.exception("CRITICAL: failed to restore recurring events for %s", email_to_delete)
        try:
            conn.update(worksheet="users", data=users_df)
        except Exception:
            logger.exception("CRITICAL: failed to restore users worksheet after deletion failure")
        return False, "מחיקת המשתמש נכשלה. בוצע ניסיון לשחזר נתונים שנמחקו; בדוק את Google Sheets ואת יומן השגיאות."

def load_user_events(user_email):
    try:
        df = conn.read(worksheet=user_email, ttl=30).dropna(how="all")
        if df.empty:
            return []
        records = []
        for _, row in df.iterrows():
            d = clean_text(row.get("date", ""))[:10]
            t = clean_text(row.get("time", ""))[:5]
            if len(t) == 4 and t[1] == ":":
                t = "0" + t
            desc = clean_text(row.get("description", ""))
            records.append({"date": d, "time": t, "description": desc})
        return records
    except Exception:
        logger.exception("Failed to load schedule for %s", user_email)
        st.error("לא ניתן לטעון את הלו״ז כרגע. לא בוצע שינוי בנתונים.")
        raise RuntimeError("Schedule worksheet unavailable")

def parse_hebrew_datetime(text):
    now = datetime.now(ISRAEL_TZ)
    target_date = now.date()

    if "מחרתיים" in text:
        target_date += timedelta(days=2)
    elif "מחר" in text:
        target_date += timedelta(days=1)
    else:
        for day_name, day_num in DAYS_MAP.items():
            if re.search(rf'(?:ביום\s+|יום\s+|\bב?){day_name}\b', text):
                current_weekday = now.weekday()
                days_ahead = (day_num - current_weekday) % 7
                target_date += timedelta(days=days_ahead)
                break

    time_match = re.search(r'(\d{1,2}):(\d{2})', text)
    if time_match:
        hour, minute = int(time_match.group(1)), int(time_match.group(2))
    else:
        hour_match = re.search(r'(?:בשעה|ב-|ב)\s*(\d{1,2})', text)
        if hour_match:
            hour = int(hour_match.group(1))
            minute = 0
            if hour < 8 and "בוקר" not in text:
                hour += 12
        else:
            return target_date, None

    return target_date, f"{hour:02d}:{minute:02d}"

def add_event(user_email, text):
    target_date, target_time = parse_hebrew_datetime(text)
    if not target_time:
        return "לא זיהיתי שעה. נסה לכתוב למשל: 'ביום חמישי בשעה 17:00 אימון'"

    date_str = target_date.strftime("%Y-%m-%d")
    new_row = pd.DataFrame([{
        "date": date_str,
        "time": target_time,
        "description": text
    }])

    try:
        existing_df = conn.read(worksheet=user_email, ttl=30).dropna(how="all")
        updated_df = pd.concat([existing_df, new_row], ignore_index=True)
        conn.update(worksheet=user_email, data=updated_df)
    except Exception:
        conn.create(worksheet=user_email, data=new_row)

    st.cache_data.clear()
    return f"✅ נשמר בלשונית האישית שלך ('{user_email}'): '{text}' (תאריך: {target_date.strftime('%d/%m/%Y')}, שעה: {target_time})"

def load_recurring_events(user_email, day_of_week):
    try:
        df = conn.read(worksheet="recurring_events", ttl=30).dropna(how="all")
        required = {"email", "day", "time", "description"}
        if not required.issubset(set(df.columns)):
            return []
        day_names = {v: k for k, v in DAYS_MAP.items()}
        day_name = day_names[day_of_week]
        events = []
        for _, row in df.iterrows():
            row_day = clean_text(row["day"])
            if row_day not in {str(day_of_week), day_name}:
                continue
            if clean_email(row["email"]) != clean_email(user_email):
                continue
            events.append({
                "time": clean_text(row["time"])[:5],
                "description": clean_text(row["description"])
            })
        return events
    except Exception:
        logger.exception("Failed to load recurring_events worksheet")
        st.error("לא ניתן לקרוא את גיליון האירועים הקבועים. יש לבדוק את הגיליון והרשאותיו.")
        raise RuntimeError("Recurring events worksheet unavailable")

def get_events_for_user_on_date(user_email, target_date, target_time=None, viewer_is_admin=False):
    date_str = target_date.strftime("%Y-%m-%d")
    day_of_week = target_date.weekday()

    all_saved_events = load_user_events(user_email)
    personal_events = [e for e in all_saved_events if e["date"] == date_str]

    # אירועים קבועים מוצגים למנהל בלבד.
    recurring_events = load_recurring_events(user_email, day_of_week) if viewer_is_admin else []

    all_day_events = sorted(personal_events + recurring_events, key=lambda x: x["time"])
    if target_time:
        all_day_events = [e for e in all_day_events if e["time"] == target_time]
    return all_day_events

def check_schedule(current_user, query_text):
    is_admin = is_user_admin(current_user)
    target_date, target_time = parse_hebrew_datetime(query_text)

    if re.search(r'מה יש לכולם', query_text):
        if not is_admin:
            return "🔒 אין לך הרשאה לצפות במשימות של משתמשים אחרים. תוכל לבדוק רק את הלו\"ז האישי שלך."

        users_df = get_all_users_df()
        all_users = users_df["email"].tolist()

        sections = []
        for u in all_users:
            u_events = get_events_for_user_on_date(u, target_date, target_time, viewer_is_admin=True)
            if u_events:
                lines = [f"  - בשעה {e['time']}: {e['description']}" for e in u_events]
                sections.append(f"**👤 {u}:**\n" + "\n".join(lines))

        header_time = f" בשעה {target_time}" if target_time else ""
        if not sections:
            return f"אין אירועים מתוכננים לאף משתמש ({target_date.strftime('%d/%m/%Y')}{header_time})."
        return f"📅 כל האירועים ({target_date.strftime('%d/%m/%Y')}{header_time}):\n\n" + "\n\n".join(sections)

    target_user = current_user
    # תמיכה בחיפוש לפי אימייל מלא או תחילת אימייל (למשל "מה יש ל-binyamin@example.com" או "מה יש לבנימין")
    email_match = re.search(r'מה יש ל-?([a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+)', query_text)
    if email_match:
        requested_user = clean_email(email_match.group(1))
        if requested_user != current_user and not is_admin:
            return "🔒 אין לך הרשאה לצפות במשימות של משתמשים אחרים. תוכל לבדוק רק את הלו\"ז האישי שלך."
        target_user = requested_user
    else:
        other_user_match = re.search(r'מה יש (ל[^\s\?]+)', query_text)
        if other_user_match:
            extracted_word = other_user_match.group(1)
            if extracted_word != "לי":
                if not is_admin:
                    return "🔒 אין לך הרשאה לצפות במשימות של משתמשים אחרים. תוכל לבדוק רק את הלו\"ז האישי שלך."
                # חיפוש התאמה לפי תחילת כתובת המייל של המשתמשים
                prefix = extracted_word[1:].lower()
                users_df = get_all_users_df()
                matched_emails = [e for e in users_df["email"].tolist() if e.startswith(prefix)]
                if matched_emails:
                    target_user = matched_emails[0]

    all_day_events = get_events_for_user_on_date(target_user, target_date, target_time, viewer_is_admin=is_admin)
    owner_label = "לך" if target_user == current_user else f"ל-'{target_user}'"
    owner_title = "שלך" if target_user == current_user else f"של '{target_user}'"

    if target_time:
        if not all_day_events:
            return f"אין {owner_label} אירועים בשעה {target_time} ({target_date.strftime('%d/%m/%Y')})."
        return f"📅 האירועים {owner_title} בשעה {target_time}:\n" + "\n".join([f"- {e['description']}" for e in all_day_events])

    if not all_day_events:
        return f"אין {owner_label} אירועים מתוכננים ליום זה ({target_date.strftime('%d/%m/%Y')})."
    return f"📅 האירועים {owner_title} ({target_date.strftime('%d/%m/%Y')}):\n" + "\n".join([f"- בשעה {e['time']}: {e['description']}" for e in all_day_events])

def render_schedule_chat(current_user):
    is_admin = is_user_admin(current_user)
    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

    placeholder = "כתוב כאן (למשל: 'מה יש לכולם מחר?', 'מה יש ל-user@gmail.com היום?' או 'בשלישי ב-16:00 רופא')..." if is_admin else "כתוב כאן (למשל: 'מה יש לי מחר?' או 'בשלישי ב-16:00 רופא')..."
    if prompt := st.chat_input(placeholder):
        clean_prompt = clean_text(prompt)
        st.session_state.messages.append({"role": "user", "content": clean_prompt})
        with st.chat_message("user"):
            st.markdown(clean_prompt)

        if "מה יש" in clean_prompt or "?" in clean_prompt:
            response = check_schedule(current_user, clean_prompt)
        else:
            response = add_event(current_user, clean_prompt)

        st.session_state.messages.append({"role": "assistant", "content": response})
        with st.chat_message("assistant"):
            st.markdown(response)

def render_admin_panel(current_user):
    st.subheader("👥 רשימת משתמשים קיימים")
    users_df = get_all_users_df()
    if not users_df.empty:
        st.dataframe(users_df[["email"]], use_container_width=True, hide_index=True)
    else:
        st.info("אין משתמשים רשומים בלשונית users.")

    st.divider()
    st.subheader("➕ הוספת משתמש חדש")
    with st.form("add_user_form", clear_on_submit=True):
        new_u = st.text_input("כתובת אימייל חדשה:")
        new_p = st.text_input("סיסמה למשתמש החדש:")
        add_btn = st.form_submit_button("הוסף משתמש")

        if add_btn:
            clean_new_u = clean_email(new_u)
            clean_new_p = clean_text(new_p)
            if not clean_new_u or "@" not in clean_new_u or not clean_new_p:
                st.warning("יש להזין כתובת אימייל תקינה וסיסמה.")
            else:
                success, msg = create_new_user(clean_new_u, clean_new_p)
                if success:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

    st.divider()
    st.subheader("🗑️ מחיקת משתמש")
    deletable_users = [u for u in users_df["email"].tolist() if u != current_user]
    if deletable_users:
        user_to_del = st.selectbox("בחר כתובת אימייל למחיקה:", deletable_users)
        confirm_delete = st.checkbox(f"אני מאשר/ת למחוק לצמיתות את המשתמש ואת כל הנתונים שלו ({user_to_del})")
        if st.button("מחק משתמש וכל הנתונים", type="primary", disabled=not confirm_delete):
            deleted, del_msg = delete_user(user_to_del)
            if deleted:
                st.success(del_msg)
                st.rerun()
            else:
                st.error(del_msg)
    else:
        st.info("אין משתמשים נוספים שניתן למחוק.")

def render_all_schedules_view():
    st.subheader("📋 צפייה מרוכזת באירועים של כל המשתמשים")
    users_df = get_all_users_df()
    all_users = users_df["email"].tolist()

    selected_user = st.selectbox("בחר משתמש לצפייה:", ["כל המשתמשים"] + all_users)
    target_users = all_users if selected_user == "כל המשתמשים" else [selected_user]

    all_rows = []
    for u in target_users:
        saved = load_user_events(u)
        for ev in saved:
            all_rows.append({
                "משתמש (אימייל)": u,
                "תאריך": ev["date"],
                "שעה": ev["time"],
                "תיאור": ev["description"]
            })

    if all_rows:
        df_all = pd.DataFrame(all_rows).sort_values(by=["תאריך", "שעה"])
        st.dataframe(df_all, use_container_width=True, hide_index=True)
    else:
        st.info("אין אירועים חד-פעמיים שמורים עבור הבחירה הנוכחית.")

# ==========================================
# זרימת המסכים הראשית
# ==========================================
if st.session_state.logged_in_user is None:
    if "login_failures" not in st.session_state:
        st.session_state.login_failures = 0
    if "login_locked_until" not in st.session_state:
        st.session_state.login_locked_until = 0.0
    st.title("🔐 התחברות למערכת")
    with st.form("login_form"):
        email_input = st.text_input("כתובת אימייל:")
        password_input = st.text_input("סיסמה:", type="password")

        col_login, col_forgot = st.columns(2)
        with col_login:
            submit_button = st.form_submit_button("התחבר", use_container_width=True)
        with col_forgot:
            forgot_button = st.form_submit_button("שכחתי את הסיסמה", use_container_width=True)

        if submit_button:
            now_ts = time.time()
            if now_ts < st.session_state.login_locked_until:
                remaining = int(st.session_state.login_locked_until - now_ts)
                st.error(f"נחסמת זמנית עקב ניסיונות התחברות כושלים. נסה שוב בעוד {max(1, (remaining + 59) // 60)} דקות.")
            else:
                clean_user = clean_email(email_input)
                clean_pass = clean_text(password_input)
                if not clean_user or not clean_pass:
                    st.warning("נא להזין כתובת אימייל וסיסמה.")
                else:
                    try:
                        if verify_login(clean_user, clean_pass):
                            st.session_state.logged_in_user = clean_user
                            st.session_state.messages = []
                            st.session_state.login_failures = 0
                            st.session_state.login_locked_until = 0.0
                            st.rerun()
                        else:
                            st.session_state.login_failures += 1
                            if st.session_state.login_failures >= 5:
                                st.session_state.login_locked_until = time.time() + 15 * 60
                                st.session_state.login_failures = 0
                                st.error("יותר מדי ניסיונות כושלים. ההתחברות נחסמה ל־15 דקות.")
                            else:
                                left = 5 - st.session_state.login_failures
                                st.error(f"❌ כתובת אימייל או סיסמה שגויים. נותרו {left} ניסיונות לפני חסימה זמנית.")
                    except Exception:
                        logger.exception("Login verification failed due to a backend error")
                        st.error("שירות ההתחברות אינו זמין כרגע. נסה שוב מאוחר יותר.")

        if forgot_button:
            clean_user = clean_email(email_input)
            if not clean_user or "@" not in clean_user:
                st.warning("נא להזין את כתובת האימייל שלך בשדה למעלה לפני הלחיצה על 'שכחתי את הסיסמה'.")
            else:
                try:
                    sent, status_msg = send_password_email(clean_user)
                    if sent:
                        st.success(status_msg)
                    else:
                        st.error(status_msg)
                except Exception:
                    logger.exception("Password recovery request failed")
                    st.error("לא ניתן להשלים את בקשת שחזור הסיסמה כרגע. נסה שוב מאוחר יותר.")
else:
    current_user = st.session_state.logged_in_user
    is_admin = is_user_admin(current_user)

    col1, col2 = st.columns([4, 1])
    with col1:
        st.title(f"📅 שלום, {current_user}")
    with col2:
        if st.button("התנתק"):
            st.session_state.logged_in_user = None
            st.session_state.messages = []
            st.rerun()

    if is_admin:
        tab_schedule, tab_all_events, tab_admin = st.tabs(["📅 הלו\"ז שלי", "📋 אירועי כל המשתמשים", "⚙️ ניהול משתמשים"])
        with tab_schedule:
            render_schedule_chat(current_user)
        with tab_all_events:
            render_all_schedules_view()
        with tab_admin:
            render_admin_panel(current_user)
    else:
        render_schedule_chat(current_user)

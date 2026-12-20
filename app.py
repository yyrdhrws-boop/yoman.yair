import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import pandas as pd
import streamlit as st
from streamlit_gsheets import GSheetsConnection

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

# רשימת מנהלים שיכולים לראות את מסך ניהול המשתמשים
ADMIN_USERS = ["יאיר"]

# לו"ז שבועי קבוע לפי שם משתמש
USER_WEEKLY_EVENTS = {
    "יאיר": {
        0: [{"time": "18:00", "description": "אור ההר (קבוע)"}],
        1: [{"time": "18:00", "description": "סניף (קבוע)"}],
        2: [
            {"time": "14:00", "description": "חוג נגרות (קבוע)"},
            {"time": "15:00", "description": "חוג הלכות תפילין (קבוע)"},
            {"time": "18:00", "description": "אור ההר (קבוע)"}
        ]
    },
    "בנימין": {
        0: [{"time": "18:00", "description": "אור ההר (קבוע)"}],
        1: [{"time": "18:00", "description": "סניף (קבוע)"}],
        2: [
            {"time": "15:00", "description": "חוג הלכות תפילין (קבוע)"},
            {"time": "18:00", "description": "אור ההר (קבוע)"}
        ]
    }
}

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

def get_all_users_df():
    try:
        df = conn.read(worksheet="users", ttl=0).dropna(how="all")
        if df.empty:
            return pd.DataFrame(columns=["username", "password"])
        df["username"] = df["username"].apply(clean_text)
        df["password"] = df["password"].apply(lambda x: clean_text(x).removesuffix(".0"))
        return df
    except Exception as e:
        st.error(f"שגיאה בקריאת לשונית users: {e}")
        return pd.DataFrame(columns=["username", "password"])

def verify_login(username, password):
    users_df = get_all_users_df()
    match = users_df[(users_df["username"] == username) & (users_df["password"] == password)]
    return not match.empty

def create_new_user(new_username, new_password):
    users_df = get_all_users_df()
    if new_username in users_df["username"].values:
        return False, f"המשתמש '{new_username}' כבר קיים במערכת."
    
    new_row = pd.DataFrame([{"username": new_username, "password": new_password}])
    updated_df = pd.concat([users_df, new_row], ignore_index=True)
    conn.update(worksheet="users", data=updated_df)
    
    try:
        empty_schedule = pd.DataFrame(columns=["date", "time", "description"])
        conn.create(worksheet=new_username, data=empty_schedule)
    except Exception:
        pass
        
    st.cache_data.clear()
    return True, f"✅ המשתמש '{new_username}' נוסף בהצלחה ונפתח עבורו גיליון אישי!"

def delete_user(username_to_delete):
    users_df = get_all_users_df()
    updated_df = users_df[users_df["username"] != username_to_delete]
    conn.update(worksheet="users", data=updated_df)
    st.cache_data.clear()
    return f"🗑️ המשתמש '{username_to_delete}' נמחק מרשימת המשתמשים."

def load_user_events(username):
    try:
        df = conn.read(worksheet=username, ttl=0).dropna(how="all")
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
        return []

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

def add_event(username, text):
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
        existing_df = conn.read(worksheet=username, ttl=0).dropna(how="all")
        updated_df = pd.concat([existing_df, new_row], ignore_index=True)
        conn.update(worksheet=username, data=updated_df)
    except Exception:
        conn.create(worksheet=username, data=new_row)
        
    st.cache_data.clear()
    return f"✅ נשמר בלשונית האישית שלך ('{username}'): '{text}' (תאריך: {target_date.strftime('%d/%m/%Y')}, שעה: {target_time})"

def check_schedule(current_user, query_text):
    other_user_match = re.search(r'מה יש (ל[^\s\?]+)', query_text)
    if other_user_match:
        extracted_word = other_user_match.group(1)
        if extracted_word != "לי" and extracted_word[1:] != current_user:
            return "🔒 אין לך הרשאה לצפות במשימות של משתמשים אחרים. תוכל לבדוק רק את הלו\"ז האישי שלך."

    target_date, target_time = parse_hebrew_datetime(query_text)
    date_str = target_date.strftime("%Y-%m-%d")
    day_of_week = target_date.weekday()
    
    all_saved_events = load_user_events(current_user)
    personal_events = [e for e in all_saved_events if e["date"] == date_str]
    
    user_recurring_schedule = USER_WEEKLY_EVENTS.get(current_user, {})
    recurring_events = user_recurring_schedule.get(day_of_week, [])
    
    all_day_events = sorted(personal_events + recurring_events, key=lambda x: x["time"])
    
    if target_time:
        matching = [e for e in all_day_events if e["time"] == target_time]
        if not matching:
            return f"אין לך אירועים בשעה {target_time} ({target_date.strftime('%d/%m/%Y')})."
        return f"📅 האירועים שלך בשעה {target_time}:\n" + "\n".join([f"- {e['description']}" for e in matching])
        
    if not all_day_events:
        return f"אין לך אירועים מתוכננים ליום זה ({target_date.strftime('%d/%m/%Y')})."
    return f"📅 האירועים שלך ({target_date.strftime('%d/%m/%Y')}):\n" + "\n".join([f"- בשעה {e['time']}: {e['description']}" for e in all_day_events])

def render_schedule_chat(current_user):
    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

    if prompt := st.chat_input("כתוב כאן (למשל: 'מה יש לי מחר?' או 'בשלישי ב-16:00 רופא')..."):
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
        st.dataframe(users_df[["username"]], use_container_width=True, hide_index=True)
    else:
        st.info("אין משתמשים רשומים בלשונית users.")

    st.divider()
    st.subheader("➕ הוספת משתמש חדש")
    with st.form("add_user_form", clear_on_submit=True):
        new_u = st.text_input("שם משתמש חדש:")
        new_p = st.text_input("סיסמה למשתמש החדש:")
        add_btn = st.form_submit_button("הוסף משתמש")
        
        if add_btn:
            clean_new_u = clean_text(new_u)
            clean_new_p = clean_text(new_p)
            if not clean_new_u or not clean_new_p:
                st.warning("יש למלא שם משתמש וסיסמה.")
            else:
                success, msg = create_new_user(clean_new_u, clean_new_p)
                if success:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

    st.divider()
    st.subheader("🗑️ מחיקת משתמש")
    deletable_users = [u for u in users_df["username"].tolist() if u != current_user]
    if deletable_users:
        user_to_del = st.selectbox("בחר משתמש למחיקה:", deletable_users)
        if st.button("מחק משתמש", type="primary"):
            del_msg = delete_user(user_to_del)
            st.success(del_msg)
            st.rerun()
    else:
        st.info("אין משתמשים נוספים שניתן למחוק.")

# ==========================================
# זרימת המסכים הראשית
# ==========================================
if st.session_state.logged_in_user is None:
    st.title("🔐 התחברות למערכת")
    with st.form("login_form"):
        username_input = st.text_input("שם משתמש:")
        password_input = st.text_input("סיסמה:", type="password")
        submit_button = st.form_submit_button("התחבר")
        
        if submit_button:
            clean_user = clean_text(username_input)
            clean_pass = clean_text(password_input)
            if not clean_user or not clean_pass:
                st.warning("נא להזין שם משתמש וסיסמה.")
            elif verify_login(clean_user, clean_pass):
                st.session_state.logged_in_user = clean_user
                st.session_state.messages = []
                st.rerun()
            else:
                st.error("❌ שם משתמש או סיסמה שגויים.")
else:
    current_user = st.session_state.logged_in_user
    
    col1, col2 = st.columns([4, 1])
    with col1:
        st.title(f"📅 שלום, {current_user}")
    with col2:
        if st.button("התנתק"):
            st.session_state.logged_in_user = None
            st.session_state.messages = []
            st.rerun()

    if current_user in ADMIN_USERS:
        tab_schedule, tab_admin = st.tabs(["📅 הלו\"ז שלי", "⚙️ ניהול משתמשים"])
        with tab_schedule:
            render_schedule_chat(current_user)
        with tab_admin:
            render_admin_panel(current_user)
    else:
        render_schedule_chat(current_user)

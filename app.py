import re
import json
import smtplib
import logging
import time
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
game_score_listener = components.declare_component("yoman_game_score_listener", path="components/game_score_listener")
import supabase_backend as db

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

# לו"ז שבועי קבוע לפי כתובת אימייל (עדכן כאן את כתובות המייל המדויקות)

DAYS_MAP = {
    "שני": 0, "שלישי": 1, "רביעי": 2, "חמישי": 3,
    "שישי": 4, "שבת": 5, "ראשון": 6
}

if "logged_in_user" not in st.session_state:
    st.session_state.logged_in_user = None
if "messages" not in st.session_state:
    st.session_state.messages = []
if "app_section" not in st.session_state:
    st.session_state.app_section = "home"

def clean_text(text):
    if pd.isna(text):
        return ""
    cleaned = re.sub(r'[\u200e\u200f\u202a-\u202e\u2066-\u2069]', '', str(text))
    return " ".join(cleaned.split())

def clean_email(email):
    return clean_text(email).lower()

def get_all_users_df():
    try:
        df = db.users_frame()
        if df.empty:
            return pd.DataFrame(columns=["email", "full_name", "manager"])
        df["email"] = df["email"].apply(clean_email)
        if "full_name" not in df.columns:
            df["full_name"] = ""
        df["full_name"] = df["full_name"].fillna("").astype(str)
        return df[["email", "full_name", "manager"]]
    except Exception:
        logger.exception("Failed to read Supabase users")
        st.error("לא ניתן לקרוא את רשימת המשתמשים כרגע. לא בוצע שינוי בנתונים.")
        raise RuntimeError("Supabase users unavailable")


def is_user_admin(email):
    try:
        return db.is_manager(clean_email(email))
    except Exception:
        logger.exception("Failed to read manager permission")
        raise RuntimeError("Could not verify manager permission")


def verify_login(email, password):
    return db.verify_password(clean_email(email), password)


def send_password_email(recipient_email):
    try:
        if not db.user_id_for_email(recipient_email):
            return False, "❌ כתובת האימייל הזו אינה רשומה במערכת."
        db.reset_password_and_email_temporary(recipient_email)
        return True, "✅ נשלחה אליך סיסמה חדשה למייל. אפשר להתחבר איתה."
    except Exception:
        logger.exception("Password recovery failed")
        return False, "❌ יצירת הסיסמה החדשה או שליחתה במייל נכשלה. פנה למנהל המערכת."


def create_new_user(new_email, new_password, full_name):
    try:
        return db.create_user(new_email, new_password, full_name)
    except Exception:
        logger.exception("Supabase user creation failed")
        return False, "יצירת המשתמש נכשלה. בדוק את יומן השגיאות."


def delete_user(email_to_delete):
    try:
        return db.delete_user(email_to_delete)
    except Exception:
        logger.exception("Supabase user deletion failed")
        return False, "מחיקת המשתמש נכשלה. לא בוצע שינוי נוסף."


def load_user_events(user_email):
    try:
        now = datetime.now(ISRAEL_TZ)
        db.delete_expired_schedule_events(
            user_email,
            now.date().isoformat(),
            now.strftime("%H:%M:%S"),
        )
        return db.load_user_events(user_email)
    except Exception:
        logger.exception("Failed to load or clean Supabase schedule for %s", user_email)
        st.error("לא ניתן לטעון או לעדכן את הלו״ז כרגע. לא בוצע שינוי נוסף.")
        raise RuntimeError("Schedule unavailable")

def parse_hebrew_datetime(text):
    now = datetime.now(ISRAEL_TZ)
    target_date = now.date()

    if "מחרתיים" in text:
        target_date += timedelta(days=2)
    elif "מחר" in text:
        target_date += timedelta(days=1)
    else:
        # Do not use regex word boundaries for Hebrew weekday names.
        # Hebrew forms such as "בשני", "יום שני" and "ביום שני" all
        # contain the weekday name itself, so match the name directly.
        normalized_query = clean_text(text)
        for day_name, day_num in DAYS_MAP.items():
            if day_name in normalized_query:
                days_ahead = (day_num - now.weekday()) % 7
                # "ביום שני הבא" means the following week's Monday when today is Monday.
                if days_ahead == 0 and re.search(r'(?:הבא|הבאה)', normalized_query):
                    days_ahead = 7
                target_date = now.date() + timedelta(days=days_ahead)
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

def clean_event_description(text):
    """Remove date/time phrases and first-person wording from a natural-language event."""
    description = clean_text(text)
    description = re.sub(
        r'^\s*(?:היום|מחרתיים|מחר|ביום\s+(?:שני|שלישי|רביעי|חמישי|שישי|שבת|ראשון)|יום\s+(?:שני|שלישי|רביעי|חמישי|שישי|שבת|ראשון))\s*',
        '',
        description
    )
    description = re.sub(r'\bבשעה\s*\d{1,2}(?::\d{2})?\b', '', description)
    description = re.sub(r'^\s*ב[-־]?\s*\d{1,2}(?::\d{2})?\s*', '', description)
    description = re.sub(r'^\s*(?:יש\s+לי|יש\s+לנו|אני\s+צריך\s+|אני\s+צריכה\s+)', '', description)
    description = re.sub(r'^\s*[,.:;\-–—]+\s*|\s*[,.:;\-–—]+\s*$', '', description)
    description = clean_text(description)
    return description or clean_text(text)


def add_event(user_email, text):
    target_date, target_time = parse_hebrew_datetime(text)
    if not target_time:
        return "לא זיהיתי שעה. נסה לכתוב למשל: 'ביום חמישי בשעה 17:00 אימון'"
    try:
        db.add_schedule_event(user_email, target_date, target_time, clean_event_description(text))
        return f"✅ נשמר בלו״ז שלך: '{clean_event_description(text)}' (תאריך: {target_date.strftime('%d/%m/%Y')}, שעה: {target_time})"
    except Exception:
        logger.exception("Failed to save event for %s", user_email)
        return "❌ שמירת האירוע נכשלה. נסה שוב מאוחר יותר."


def load_recurring_events(user_email, day_of_week):
    day_names = {v: k for k, v in DAYS_MAP.items()}
    try:
        return db.load_recurring_events(user_email, day_names[day_of_week], day_of_week)
    except Exception:
        logger.exception("Failed to load recurring events")
        st.error("לא ניתן לקרוא את האירועים הקבועים כרגע.")
        raise RuntimeError("Recurring events unavailable")

def get_events_for_user_on_date(user_email, target_date, target_time=None, viewer_is_admin=False):
    date_str = target_date.strftime("%Y-%m-%d")
    day_of_week = target_date.weekday()

    all_saved_events = load_user_events(user_email)
    personal_events = [e for e in all_saved_events if e["date"] == date_str]

    # אירועים קבועים מוצגים גם למשתמש שאליו הם משויכים, ולא רק למנהל.
    recurring_events = load_recurring_events(user_email, day_of_week)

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
                lines = [f"  - בשעה {e['time']}: {clean_event_description(e['description'])}" for e in u_events]
                user_name_rows = users_df[users_df["email"] == u]
                display_name = user_name_rows.iloc[0]["full_name"] or u
                sections.append(f"**👤 {display_name} ({u}):**\n" + "\n".join(lines))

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
                # חיפוש לפי שם פרטי או תחילת כתובת אימייל.
                search_term = clean_text(extracted_word[1:]).lower()
                users_df = get_all_users_df()
                matches = users_df[
                    users_df["email"].str.startswith(search_term, na=False)
                    | users_df["full_name"].str.lower().str.split().apply(lambda parts: search_term in parts)
                ]
                if len(matches) == 1:
                    target_user = matches.iloc[0]["email"]
                elif len(matches) > 1:
                    names = [f'{row["full_name"] or row["email"]} ({row["email"]})' for _, row in matches.iterrows()]
                    return "מצאתי כמה משתמשים מתאימים. נא לציין אימייל מלא: " + ", ".join(names)
                else:
                    return f"לא נמצא משתמש בשם או באימייל '{search_term}'."

    all_day_events = get_events_for_user_on_date(target_user, target_date, target_time, viewer_is_admin=is_admin)
    users_for_label = get_all_users_df()
    selected_rows = users_for_label[users_for_label["email"] == target_user]
    display_name = (
        str(selected_rows.iloc[0]["full_name"]).strip()
        if not selected_rows.empty and str(selected_rows.iloc[0]["full_name"]).strip()
        else target_user
    )
    owner_label = "לך" if target_user == current_user else f"ל-{display_name}"
    owner_title = "שלך" if target_user == current_user else f"של {display_name}"

    if target_time:
        if not all_day_events:
            return f"אין {owner_label} אירועים בשעה {target_time} ({target_date.strftime('%d/%m/%Y')})."
        return f"📅 האירועים {owner_title} בשעה {target_time}:\n" + "\n".join([f"- {clean_event_description(e['description'])}" for e in all_day_events])

    if not all_day_events:
        return f"אין {owner_label} אירועים מתוכננים ליום זה ({target_date.strftime('%d/%m/%Y')})."
    return f"📅 האירועים {owner_title} ({target_date.strftime('%d/%m/%Y')}):\n" + "\n".join([f"- בשעה {e['time']}: {clean_event_description(e['description'])}" for e in all_day_events])

@st.dialog("🐍 משחק סנייק", width="large")
def render_snake_game():
    st.caption("השתמש בחיצים או במקשי W/A/S/D. בטלפון אפשר להשתמש בכפתורי הכיוון.")
    game_html = r"""
    <div style="font-family:Arial,sans-serif;text-align:center;color:#17202a">
      <div style="font-size:18px;font-weight:700;margin:4px">ניקוד: <span id="score">0</span></div>
      <canvas id="board" width="400" height="400" tabindex="0"
        style="width:min(100%,400px);height:auto;background:#101820;border:3px solid #52616b;border-radius:12px;display:block;margin:8px auto;outline:none"></canvas>
      <div id="status" style="min-height:24px;font-weight:700;margin:6px">לחץ על התחל כדי לשחק</div>
      <button id="start" style="padding:9px 22px;border:0;border-radius:8px;background:#16834a;color:white;font-size:16px;cursor:pointer">התחל / משחק חדש</button>
      <div style="display:grid;grid-template-columns:repeat(3,54px);gap:6px;justify-content:center;margin:12px auto">
        <span></span><button data-dir="up">⬆️</button><span></span>
        <button data-dir="left">⬅️</button><button data-dir="down">⬇️</button><button data-dir="right">➡️</button>
      </div>
      <div style="font-size:12px;color:#52616b">אכול את הריבועים האדומים, צבור נקודות והימנע מהקירות ומהנחש.</div>
    </div>
    <script>
    (() => {
      function saveGameResult(game,score,outcome){try{window.parent.postMessage({type:'yoman_game_result',game:game,score:Number(score||0),outcome:outcome||null,nonce:String(Date.now())},'*')}catch(e){console.error('Could not send game result',e)}}
      const canvas=document.getElementById('board'),ctx=canvas.getContext('2d');
      const scoreEl=document.getElementById('score'),statusEl=document.getElementById('status');
      const startBtn=document.getElementById('start'),cell=20,count=20;
      let snake,food,dir,nextDir,score,timer,running=false;
      function placeFood(){ do {food={x:Math.floor(Math.random()*count),y:Math.floor(Math.random()*count)};} while(snake.some(p=>p.x===food.x&&p.y===food.y));}
      function draw(){
        ctx.fillStyle='#101820';ctx.fillRect(0,0,400,400);
        // עדין של לוח המשחק
        ctx.strokeStyle='rgba(255,255,255,.045)';ctx.lineWidth=1;
        for(let n=1;n<count;n++){ctx.beginPath();ctx.moveTo(n*cell,0);ctx.lineTo(n*cell,400);ctx.stroke();ctx.beginPath();ctx.moveTo(0,n*cell);ctx.lineTo(400,n*cell);ctx.stroke();}
        // תפוח אדום עם גבעול ועלעל
        const fx=food.x*cell+10,fy=food.y*cell+11;
        ctx.save();ctx.translate(fx,fy);
        ctx.fillStyle='#e53935';ctx.beginPath();ctx.arc(-3,1,7,0,Math.PI*2);ctx.arc(4,1,7,0,Math.PI*2);ctx.quadraticCurveTo(8,10,0,10);ctx.quadraticCurveTo(-8,10,-10,2);ctx.fill();
        ctx.strokeStyle='#704321';ctx.lineWidth=2.3;ctx.beginPath();ctx.moveTo(0,-5);ctx.quadraticCurveTo(1,-9,3,-11);ctx.stroke();
        ctx.fillStyle='#63c653';ctx.beginPath();ctx.ellipse(7,-8,5,2.5,-.5,0,Math.PI*2);ctx.fill();
        ctx.restore();
        // גוף הנחש: ריבועים ירוקים; הראש נשאר עגול ומעוצב
        snake.forEach((p,i)=>{
          const x=p.x*cell+10,y=p.y*cell+10;
          if(i===0){
            ctx.fillStyle='#a6e66b';
            ctx.beginPath();ctx.arc(x,y,9,0,Math.PI*2);ctx.fill();
            ctx.strokeStyle='rgba(10,65,25,.55)';ctx.lineWidth=1.2;ctx.stroke();
          }else{
            const size=16;
            ctx.fillStyle=i%2?'#55bd58':'#48aa50';
            ctx.fillRect(x-size/2,y-size/2,size,size);
            ctx.strokeStyle='rgba(10,65,25,.65)';ctx.lineWidth=1.2;
            ctx.strokeRect(x-size/2,y-size/2,size,size);
            ctx.fillStyle='rgba(220,255,190,.28)';
            ctx.fillRect(x-size/2+3,y-size/2+3,3,3);
          }
        });
        // פנים, עיניים ולשון על ראש הנחש
        if(snake.length){
          const h=snake[0],cx=h.x*cell+10,cy=h.y*cell+10;
          const perp={x:-dir.y,y:dir.x};
          for(const side of [-1,1]){
            const ex=cx+dir.x*3+perp.x*side*4,ey=cy+dir.y*3+perp.y*side*4;
            ctx.fillStyle='white';ctx.beginPath();ctx.arc(ex,ey,2.5,0,Math.PI*2);ctx.fill();
            ctx.fillStyle='#142018';ctx.beginPath();ctx.arc(ex+dir.x*.8,ey+dir.y*.8,1.2,0,Math.PI*2);ctx.fill();
          }
          ctx.strokeStyle='#ef6570';ctx.lineWidth=2;ctx.lineCap='round';ctx.beginPath();
          ctx.moveTo(cx+dir.x*8,cy+dir.y*8);ctx.lineTo(cx+dir.x*13-dir.y*2,cy+dir.y*13+dir.x*2);ctx.stroke();
        }
      }
      function end(){running=false;clearInterval(timer);statusEl.textContent='המשחק הסתיים! הניקוד שלך: '+score;saveGameResult('snake',score);}
      function tick(){
        dir=nextDir;const head={x:snake[0].x+dir.x,y:snake[0].y+dir.y};
        if(head.x<0||head.y<0||head.x>=count||head.y>=count||snake.some((p,i)=>i<snake.length-1&&p.x===head.x&&p.y===head.y)){end();return;}
        snake.unshift(head);
        if(head.x===food.x&&head.y===food.y){score+=10;scoreEl.textContent=score;placeFood();}else snake.pop();
        draw();
      }
      function setDir(d){if(!running)return;const map={up:{x:0,y:-1},down:{x:0,y:1},left:{x:-1,y:0},right:{x:1,y:0}};const n=map[d];if(n.x!==-dir.x||n.y!==-dir.y)nextDir=n;}
      function start(){clearInterval(timer);snake=[{x:10,y:10},{x:9,y:10},{x:8,y:10}];dir={x:1,y:0};nextDir=dir;score=0;scoreEl.textContent='0';running=true;statusEl.textContent='בהצלחה!';placeFood();draw();timer=setInterval(tick,125);canvas.focus();}
      document.addEventListener('keydown',e=>{const k=e.key.toLowerCase();const keys={arrowup:'up',w:'up',arrowdown:'down',s:'down',arrowleft:'left',a:'left',arrowright:'right',d:'right'};if(keys[k]){e.preventDefault();setDir(keys[k]);}});
      document.querySelectorAll('[data-dir]').forEach(b=>{b.style.cssText='padding:10px;border:0;border-radius:8px;background:#e8eef2;font-size:18px;cursor:pointer';b.addEventListener('click',()=>setDir(b.dataset.dir));});
      startBtn.addEventListener('click',start);snake=[{x:10,y:10}];food={x:15,y:10};draw();
    })();
    </script>
    """
    components.html(game_html, height=570, scrolling=False)




@st.dialog("⚔️ קרב הניחושים", width="large")
def render_guess_battle(current_user):
    st.caption("נחשו בתורות מספר סודי בין 1 ל־100. הראשון שמנחש נכון מנצח.")
    mode = st.radio("בחר מצב משחק", ["נגד הבוט", "נגד חבר"], horizontal=True, key="guess_battle_mode")
    if mode == "נגד הבוט":
        html = r"""
        <div id="guess-battle" dir="rtl" style="font-family:Arial,sans-serif;text-align:center;color:#243047;background:linear-gradient(145deg,#f7f9ff,#eef2ff);padding:14px;border-radius:18px;max-width:760px;margin:auto;box-sizing:border-box">
          <style>
            #guess-battle .gb-score{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:12px}
            #guess-battle .gb-player{background:white;border:1px solid #e0e7ff;border-radius:14px;padding:12px;box-shadow:0 3px 10px #263b6b12;font-size:15px}
            #guess-battle .gb-player b{display:block;font-size:25px;margin-top:3px;color:#4f46e5}
            #guess-battle .gb-status{margin:12px 0;padding:15px;background:white;border:1px solid #dfe5f5;border-radius:14px;font-size:17px;font-weight:700;box-shadow:0 3px 10px #263b6b0c}
            #guess-battle .gb-range{color:#4f46e5;font-weight:700;margin:10px 0}
            #guess-battle .gb-entry{display:flex;gap:8px;margin:12px 0}
            #guess-battle input{width:100%;min-width:0;padding:13px;border:2px solid #cbd5e1;border-radius:12px;font-size:20px;text-align:center;box-sizing:border-box}
            #guess-battle button{cursor:pointer;transition:transform .12s,filter .12s}
            #guess-battle button:active{transform:scale(.97)}
            #guess-battle .gb-primary{padding:11px 23px;background:linear-gradient(135deg,#6366f1,#7c3aed);color:white;border:0;border-radius:12px;font-weight:bold;font-size:16px;min-width:92px}
            #guess-battle .gb-grid{display:grid;grid-template-columns:repeat(10,minmax(0,1fr));gap:4px;background:#e8edfb;padding:8px;border-radius:13px}
            #guess-battle .gb-grid button{padding:7px 0;border:1px solid #dce3f2;border-radius:7px;background:white;font-size:12px;color:#29324a}
            #guess-battle .gb-grid button:disabled{background:#e1e5ee;color:#9aa3b2;cursor:default}
            #guess-battle .gb-logs{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:12px}
            #guess-battle .gb-log{background:white;border:1px solid #e3e8f4;border-radius:12px;padding:10px;min-height:62px}
            #guess-battle .gb-log div{margin-top:6px}
            @media(max-width:480px){#guess-battle{padding:9px}#guess-battle .gb-grid{gap:3px;padding:5px}#guess-battle .gb-grid button{font-size:10px;padding:6px 0}#guess-battle .gb-logs{gap:6px}#guess-battle .gb-log{font-size:13px;padding:7px}}
          </style>
          <div class="gb-score"><div class="gb-player">🧑 אתה<b id="gbs">0</b></div><div class="gb-player">🤖 הבוט<b id="gbb">0</b></div></div>
          <div id="gbm" class="gb-status">🎯 התור שלך! בחר מספר</div>
          <div id="gbr" class="gb-range">טווח אפשרי: 1 עד 100</div>
          <div class="gb-entry"><input id="gbi" type="number" min="1" max="100" placeholder="הקלד מספר"><button id="gbgo" class="gb-primary">נחש!</button></div>
          <div id="gbgrid" class="gb-grid"></div>
          <div class="gb-logs"><div class="gb-log"><b>🧑 הניחושים שלך</b><div id="gbpl"></div></div><div class="gb-log"><b>🤖 ניחושי הבוט</b><div id="gbbl"></div></div></div>
        </div>
        <script>
        (()=>{const saveGameResult=(game,score,outcome)=>{try{window.parent.postMessage({type:'yoman_game_result',game:game,score:Number(score||0),outcome:outcome||null,nonce:String(Date.now())},'*')}catch(e){console.error('Could not send game result',e)}};const $=id=>document.getElementById(id),grid=$('gbgrid'),input=$('gbi');let secret,lo,hi,turn,done,pw=0,bw=0;
        function chip(el,n,color){let s=document.createElement('span');s.textContent=n;s.style.cssText='display:inline-block;margin:3px;padding:3px 8px;border-radius:20px;background:'+color+';font-weight:bold';el.appendChild(s)}
        function draw(){grid.innerHTML='';for(let n=lo;n<=hi;n++){let c=document.createElement('button');c.textContent=n;c.disabled=done||!turn;c.style.cssText='padding:5px 0;border:1px solid #dce2ed;border-radius:5px;background:white;font-size:11px';c.onclick=()=>{c.style.background='#22c55e';c.style.color='white';c.style.borderColor='#16a34a';input.value=n;setTimeout(guess,120)};grid.appendChild(c)}$('gbr').textContent='טווח אפשרי: '+lo+' עד '+hi}
        function start(){secret=Math.floor(Math.random()*100)+1;lo=1;hi=100;turn=true;done=false;$('gbpl').innerHTML='';$('gbbl').innerHTML='';$('gbm').textContent='🎯 משחק חדש! התור שלך — בחר מספר';input.disabled=false;$('gbgo').disabled=false;input.value='';draw()}
        function end(w){done=true;if(w==='p'){pw++;$('gbs').textContent=pw;$('gbm').textContent='🏆 ניצחת! המספר הוא '+secret+' — המשחק הבא מתחיל בעוד רגע…';saveGameResult('guess_battle',0,'win')}else{bw++;$('gbb').textContent=bw;$('gbm').textContent='🤖 הבוט ניצח! המספר היה '+secret+' — המשחק הבא מתחיל בעוד רגע…';saveGameResult('guess_battle',0,'loss')}draw();start()}
        function narrow(n){if(n<secret)lo=n+1;else hi=n-1;draw()}
        function guess(){if(done||!turn)return;let n=Number(input.value);if(!Number.isInteger(n)||n<lo||n>hi){$('gbm').textContent='בחר מספר בין '+lo+' ל־'+hi;return}chip($('gbpl'),n,'#bbf7d0');input.value='';if(n===secret){end('p');return}narrow(n);$('gbm').textContent=n<secret?'📉 נמוך מדי!':'📈 גבוה מדי!';turn=false;input.disabled=true;$('gbgo').disabled=true;$('gbm').textContent='🤖 הבוט חושב על הניחוש שלו…';draw();setTimeout(bot,1200)}
        function bot(){if(done)return;let n=Math.floor((lo+hi)/2);chip($('gbbl'),n,'#f3e8ff');if(n===secret){end('b');return}narrow(n);$('gbm').textContent='התור שלך! הבוט ניחש '+n+' — '+(n<secret?'נמוך מדי':'גבוה מדי');turn=true;input.disabled=false;$('gbgo').disabled=false;draw()}
        $('gbgo').onclick=guess;input.addEventListener('keydown',e=>{if(e.key==='Enter')guess()});start()})();
        </script>"""
        components.html(html, height=650, scrolling=True)
        return

    st.info("כדי להופיע ברשימת השחקנים, השאר את המסך פתוח ולחץ על רענון. החבר צריך להיכנס גם הוא למסך ״נגד חבר״.")
    try:
        db.set_duel_searching(current_user, True)
        if st.button("🔄 רענן שחקנים ובקשות", use_container_width=True):
            st.rerun()
        my_id = db.user_id_for_email(current_user)
        active = db.get_active_duel(current_user)
        if active:
            st.subheader("⚔️ המשחק שלך")
            opponent = active["player2_name"] if active["player1_id"] == my_id else active["player1_name"]
            st.write(f"יריב: **{opponent}**")
            if active["status"] == "finished":
                st.success("🏆 ניצחת!" if active.get("winner_id") == my_id else "המשחק הסתיים — היריב ניצח.")
            elif active["turn_user_id"] == my_id:
                st.success(f"התור שלך! טווח: {active['min_possible']} עד {active['max_possible']}")
                with st.form("number_duel_guess_form"):
                    guess = st.number_input("הניחוש שלך", min_value=int(active["min_possible"]), max_value=int(active["max_possible"]), step=1)
                    submitted = st.form_submit_button("נחש")
                if submitted:
                    db.submit_duel_guess(current_user, active["id"], int(guess))
                    st.rerun()
            else:
                st.info(f"ממתין ליריב. הטווח: {active['min_possible']} עד {active['max_possible']}. לחץ רענן כדי לבדוק.")
            for item in active.get("guesses", []):
                st.caption(f"{item.get('player_name','שחקן')}: {item.get('guess')} — {item.get('hint','')}")
        else:
            requests = db.list_duel_requests(current_user)
            if requests:
                st.subheader("📩 בקשות משחק")
                for req in requests:
                    c1,c2,c3 = st.columns([3,1,1])
                    c1.write(f"**{req['from_name']}** רוצה לשחק איתך")
                    if c2.button("קבל", key=f"duel_accept_{req['id']}"):
                        db.respond_duel_request(current_user, req["id"], True)
                        st.rerun()
                    if c3.button("דחה", key=f"duel_reject_{req['id']}"):
                        db.respond_duel_request(current_user, req["id"], False)
                        st.rerun()
            st.subheader("🟢 שחקנים שמחפשים חבר")
            players = db.list_duel_players(current_user)
            if not players:
                st.caption("כרגע אין שחקנים זמינים. בקש מחבר לפתוח את המסך הזה.")
            for player in players:
                c1,c2 = st.columns([3,1])
                c1.write(f"👤 **{player['name']}**")
                if c2.button("שלח בקשה", key=f"duel_invite_{player['id']}"):
                    db.create_duel_request(current_user, player["id"])
                    st.success("הבקשה נשלחה!")
                    st.rerun()
    except Exception as exc:
        logger.exception("Number duel matchmaking failed")
        st.error("לא ניתן להתחבר לחיפוש השחקנים.")
        st.caption(f"פרטי השגיאה: {type(exc).__name__}: {exc}")


@st.dialog("🟢 דודל ג'מפ", width="large")
def render_doodle_jump():
    st.caption("קפוץ בין הפלטפורמות, אסוף גובה והיזהר לא ליפול! תנועה: חיצים או A/D. בטלפון אפשר להשתמש בכפתורים.")
    game_html = r"""
    <div id="doodle-wrap" style="font-family:Arial,sans-serif;text-align:center;color:#17202a">
      <div style="display:flex;justify-content:center;gap:24px;font-weight:700;margin:4px">
        <span>ניקוד: <b id="dj-score">0</b></span>
        <span>שיא במשחק: <b id="dj-best">0</b></span>
      </div>
      <canvas id="doodle-board" width="480" height="600" tabindex="0"
        style="width:min(100%,480px);height:auto;display:block;margin:8px auto;background:linear-gradient(#bcecff,#f4fbff);border:3px solid #5486a5;border-radius:12px;outline:none;touch-action:none"></canvas>
      <div id="dj-status" style="min-height:24px;font-weight:700;margin:5px">לחץ על התחל כדי לשחק</div>
      <button id="dj-start" style="padding:9px 24px;border:0;border-radius:8px;background:#218849;color:white;font-size:16px;cursor:pointer">התחל / משחק חדש</button>
      <div style="display:flex;justify-content:center;gap:18px;margin:12px">
        <button data-move="-1" style="padding:10px 24px;border:0;border-radius:8px;background:#e7edf1;font-size:22px">⬅️</button>
        <button data-move="1" style="padding:10px 24px;border:0;border-radius:8px;background:#e7edf1;font-size:22px">➡️</button>
      </div>
    </div>
    <script>
    (() => {
      function saveGameResult(game,score,outcome){try{window.parent.postMessage({type:'yoman_game_result',game:game,score:Number(score||0),outcome:outcome||null,nonce:String(Date.now())},'*')}catch(e){console.error('Could not send game result',e)}}
      const canvas=document.getElementById('doodle-board'),ctx=canvas.getContext('2d');
      const scoreEl=document.getElementById('dj-score'),bestEl=document.getElementById('dj-best'),statusEl=document.getElementById('dj-status');
      const W=480,H=600;
      let player,platforms,score,cameraY,keys={},running=false,raf=0,highest=0,monsters=[],ufo=[],powerups=[],jet=0,hat=0,invincible=0,frame=0;
      bestEl.textContent='0';
      function makePlatform(y,x){const r=Math.random();return {x,y,w:72,h:12,type:r<.12?'moving':r<.22?'break':r<.30?'spring':'normal',dx:Math.random()<.5?-1.2:1.2,used:false};}
      function reset(){
        cancelAnimationFrame(raf);score=0;cameraY=0;highest=0;keys={};monsters=[];ufo=[];powerups=[];jet=0;hat=0;invincible=0;frame=0;
        player={x:W/2-17,y:H-95,w:34,h:38,vx:0,vy:-10.5};
        platforms=[makePlatform(H-35,W/2-36)];
        for(let i=1;i<11;i++) platforms.push(makePlatform(H-35-i*57,Math.random()*(W-82)));
        scoreEl.textContent='0';running=true;statusEl.textContent='קפוץ גבוה!';draw();loop();
      }
      function draw(){
        ctx.clearRect(0,0,W,H);
        const grad=ctx.createLinearGradient(0,0,0,H);grad.addColorStop(0,'#a8e4ff');grad.addColorStop(1,'#f7fcff');ctx.fillStyle=grad;ctx.fillRect(0,0,W,H);
        ctx.fillStyle='rgba(255,255,255,.65)';
        for(let i=0;i<7;i++){const x=(i*91+30)%W,y=(i*113+35+cameraY*.18)%H;ctx.beginPath();ctx.arc(x,y,18,0,Math.PI*2);ctx.arc(x+19,y+3,14,0,Math.PI*2);ctx.fill();}
        platforms.forEach(p=>{const y=p.y-cameraY;ctx.fillStyle=p.type==='break'?'#d85b55':p.type==='moving'?'#e4b83e':p.type==='spring'?'#398fc5':'#3eaa55';ctx.fillRect(p.x,y,p.w,p.h);ctx.fillStyle='#ffffff88';ctx.fillRect(p.x,y,p.w,3);if(p.type==='spring'){ctx.font='17px Arial';ctx.fillText('🌀',p.x+25,y-5);}});monsters.forEach(m=>{const y=m.y-cameraY;ctx.font='32px Arial';ctx.fillText('👾',m.x,y+28);});ufo.forEach(m=>{const y=m.y-cameraY;ctx.font='34px Arial';ctx.fillText('🛸',m.x,y+28);});powerups.forEach(p=>{if(!p.used){ctx.font='27px Arial';ctx.fillText(p.type==='jet'?'🎒':'🎩',p.x,p.y-cameraY+25);}});
        const py=player.y-cameraY;
        // דמות ירוקה בסגנון דודל ג'מפ
        ctx.fillStyle=jet>0?'#ff9633':'#70c94b';ctx.beginPath();ctx.ellipse(player.x+17,py+19,17,19,0,0,Math.PI*2);ctx.fill();if(hat>0){ctx.fillStyle='#e8c547';ctx.fillRect(player.x+1,py-5,32,5);ctx.fillRect(player.x+9,py-13,16,9);}if(jet>0){ctx.font='24px Arial';ctx.fillText('🔥',player.x+3,py+58);}
        ctx.fillStyle='white';ctx.beginPath();ctx.arc(player.x+11,py+14,5,0,Math.PI*2);ctx.arc(player.x+23,py+14,5,0,Math.PI*2);ctx.fill();
        ctx.fillStyle='#263238';ctx.beginPath();ctx.arc(player.x+12,py+14,2,0,Math.PI*2);ctx.arc(player.x+24,py+14,2,0,Math.PI*2);ctx.fill();
        ctx.strokeStyle='#263238';ctx.lineWidth=2;ctx.beginPath();ctx.arc(player.x+17,py+22,5,.15,Math.PI-.15);ctx.stroke();
        ctx.fillStyle='#f4a261';ctx.fillRect(player.x+4,py+34,10,5);ctx.fillRect(player.x+20,py+34,10,5);
      }
      function loop(){
        if(!running)return;
        frame++;const oldBottom=player.y+player.h;
        player.vx=((keys.left?-1:0)+(keys.right?1:0))*5.2;
        player.x+=player.vx;
        if(player.x>W)player.x=-player.w;if(player.x+player.w<0)player.x=W;
        if(jet>0){player.vy=-12.5;jet--;}else if(hat>0){player.vy=Math.min(player.vy,.4);hat--;}else{player.vy+=.34;}player.y+=player.vy;
        platforms.forEach(p=>{if(p.type==='moving'){p.x+=p.dx;if(p.x<0||p.x+p.w>W)p.dx*=-1;}});
        if(player.vy>0&&jet<=0&&hat<=0){
          for(const p of platforms){
            if(oldBottom<=p.y+3&&player.y+player.h>=p.y&&player.x+player.w>p.x&&player.x<p.x+p.w&&!p.used){
              if(p.type==='break'){p.used=true;p.y=H+999;}else{player.vy=p.type==='spring'?-17:-10.5;}
              break;
            }
          }
        }
        if(player.y-cameraY< H*.38){cameraY=player.y-H*.38;}
        const top=cameraY;
        platforms=platforms.filter(p=>p.y-cameraY<H+30&&!p.used);monsters=monsters.filter(m=>m.y-cameraY<H+60);ufo=ufo.filter(m=>m.x>-80&&m.x<W+80);powerups=powerups.filter(p=>p.y-cameraY<H+40&&!p.used);
        while(Math.min(...platforms.map(p=>p.y))>cameraY-100){
          const minY=Math.min(...platforms.map(p=>p.y));
          platforms.push(makePlatform(minY-54-Math.random()*18,Math.random()*(W-82)));if(Math.random()<.28)monsters.push({x:Math.random()*(W-40),y:minY-100-Math.random()*80,dx:Math.random()<.5?-1.3:1.3});if(Math.random()<.18)ufo.push({x:Math.random()<.5?-60:W+20,y:minY-150-Math.random()*100,dx:Math.random()<.5?2:-2});if(Math.random()<.22)powerups.push({x:Math.random()*(W-30),y:minY-70-Math.random()*90,type:Math.random()<.5?'jet':'hat',used:false});
        }
        monsters.forEach(m=>m.x+=m.dx);ufo.forEach(m=>m.x+=m.dx);if(invincible>0)invincible--;for(const m of monsters){if(player.x+player.w>m.x+5&&player.x<m.x+35&&player.y+player.h>m.y+5&&player.y<m.y+34){if(player.vy>1&&player.y+player.h-m.y<18){m.y=H+999;player.vy=-12;score+=25;}else if(invincible<=0){running=false;statusEl.textContent='נגעת במפלצת! ניקוד: '+score;draw();saveGameResult('doodle_jump',score);return;}}}for(const m of ufo){if(player.x+player.w>m.x+5&&player.x<m.x+55&&player.y+player.h>m.y+5&&player.y<m.y+30&&invincible<=0){running=false;statusEl.textContent='החללית תפסה אותך! ניקוד: '+score;draw();saveGameResult('doodle_jump',score);return;}}for(const p of powerups){if(!p.used&&player.x+player.w>p.x&&player.x<p.x+28&&player.y+player.h>p.y&&player.y<p.y+28){p.used=true;if(p.type==='jet'){jet=150;hat=0;statusEl.textContent='🎒 סילון! טוס למעלה!';}else{hat=110;jet=0;statusEl.textContent='🎩 כובע תעופה!';}}}score=Math.max(score,Math.floor(Math.max(0,-cameraY)/10));
        scoreEl.textContent=score;
        if(player.y-cameraY>H+35){running=false;statusEl.textContent='נפלת! הניקוד שלך: '+score;draw();saveGameResult('doodle_jump',score);return;}
        draw();raf=requestAnimationFrame(loop);
      }
      function keyDown(e){const k=e.key.toLowerCase();if(['arrowleft','arrowright','a','d',' '].includes(k))e.preventDefault();if(k==='arrowleft'||k==='a')keys.left=true;if(k==='arrowright'||k==='d')keys.right=true;}
      function keyUp(e){const k=e.key.toLowerCase();if(k==='arrowleft'||k==='a')keys.left=false;if(k==='arrowright'||k==='d')keys.right=false;}
      document.addEventListener('keydown',keyDown);document.addEventListener('keyup',keyUp);
      document.querySelectorAll('[data-move]').forEach(b=>{
        const side=b.dataset.move==='-1'?'left':'right';
        b.addEventListener('pointerdown',e=>{e.preventDefault();keys[side]=true;});
        ['pointerup','pointerleave','pointercancel'].forEach(ev=>b.addEventListener(ev,()=>keys[side]=false));
      });
      document.getElementById('dj-start').addEventListener('click',reset);
      platforms=[makePlatform(H-35,W/2-36)];player={x:W/2-17,y:H-95,w:34,h:38};score=0;cameraY=0;draw();
    })();
    </script>
    """
    components.html(game_html, height=760, scrolling=False)


@st.dialog("🧱 עולם הבנייה בתלת־ממד", width="large")
def render_build_game(current_user):
    st.caption("גרור את העכבר בתוך העולם כדי להסתכל לצדדים ולמעלה/למטה. לחיצה קצרה מוסיפה בלוק, לחיצה ימנית מסירה. תנועה: החיצים או W/A/S/D, קפיצה: רווח.")
    game_html = r"""
    <div id="voxel-shell" style="font-family:Arial,sans-serif;color:#17202a;text-align:center">
      <div id="voxel-game">
      <div style="display:flex;justify-content:center;align-items:center;gap:8px;flex-wrap:wrap;margin:5px 0 9px">
        <strong>🧱 Minecraft</strong>
      </div>
      <div style="display:flex;gap:7px;justify-content:center;flex-wrap:wrap;margin:5px 0 9px">
        <button class="block" data-color="#4caf50">🟩 דשא</button>
        <button class="block" data-color="#8b5a2b">🟫 אדמה</button>
        <button class="block" data-color="#888f98">⬜ אבן</button>
        <button class="block" data-color="#a66a32">🪵 עץ</button>
        <button class="block" data-color="#e0c04e">🟨 חול</button>
      </div>
      <div style="position:relative;width:100%;height: min(58vh,520px);min-height:330px;background:#9bd7f5;border-radius:10px;overflow:hidden">
        <div id="view" style="width:100%;height:100%;cursor:crosshair"></div>
        <div style="position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);color:white;font-size:23px;text-shadow:0 1px 3px #000;pointer-events:none">+</div>
        <div style="position:absolute;left:8px;top:8px;background:#0008;color:white;padding:5px 8px;border-radius:6px;font-size:12px">לחץ על העולם לנעילת העכבר · Esc לשחרור</div>
      </div>
      <div style="display:flex;justify-content:center;gap:9px;flex-wrap:wrap;margin:10px">
        <button id="add-block">＋ הוסף בלוק</button><button id="remove-block">－ הסר בלוק</button><button id="reset-world">↻ עולם חדש</button>
      </div>
      <div style="display:flex;justify-content:center;align-items:center;gap:8px;flex-wrap:wrap;margin:8px">
        <button class="move" data-key="KeyW">⬆ קדימה</button>
        <button class="move" data-key="KeyA">⬅ שמאלה</button>
        <button class="move" data-key="KeyS">⬇ אחורה</button>
        <button class="move" data-key="KeyD">➡ ימינה</button>
        <button class="move" data-key="Space">⤒ קפיצה</button>
      </div>
      <div id="game-status" style="font-size:13px;color:#52616b">בלוק נבחר: דשא</div>
      </div>
    </div>
    <style>
      #voxel-shell button{border:0;border-radius:7px;padding:8px 12px;background:#e7edf1;cursor:pointer;font-weight:600}
      #voxel-game button{border:0;border-radius:7px;padding:8px 12px;background:#e7edf1;cursor:pointer;font-weight:600}
      #voxel-game button.selected{background:#267a45;color:white;outline:2px solid #174d2b}
      #voxel-game #add-block{background:#218849;color:white}#voxel-game #remove-block{background:#b9473f;color:white}
    </style>
    <script src="https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js"></script>
    <script>
    (()=>{
      const host=document.getElementById('view'),status=document.getElementById('game-status');
      if(!window.THREE){status.textContent='לא ניתן לטעון את מנוע התלת־ממד. בדוק חיבור לאינטרנט ורענן.';return;}
      const scene=new THREE.Scene();scene.background=new THREE.Color(0x9bd7f5);scene.fog=new THREE.Fog(0x9bd7f5,18,42);
      const camera=new THREE.PerspectiveCamera(72,host.clientWidth/host.clientHeight,.1,100);camera.position.set(8,3.2,13);
      const renderer=new THREE.WebGLRenderer({antialias:true});renderer.setPixelRatio(Math.min(devicePixelRatio,2));renderer.setSize(host.clientWidth,host.clientHeight);renderer.shadowMap.enabled=true;host.appendChild(renderer.domElement);
      scene.add(new THREE.HemisphereLight(0xffffff,0x71845d,1.5));const sun=new THREE.DirectionalLight(0xffffff,1.1);sun.position.set(8,18,10);scene.add(sun);
      const materials={};const colors=['#4caf50','#8b5a2b','#888f98','#a66a32','#e0c04e'];let selected=colors[0];
      colors.forEach(c=>materials[c]=new THREE.MeshLambertMaterial({color:c}));
      const geo=new THREE.BoxGeometry(1,1,1),blocks=new Map(),ray=new THREE.Raycaster(),center=new THREE.Vector2(0,0);
      function key(x,y,z){return x+','+y+','+z;}
      function put(x,y,z,color){const k=key(x,y,z);if(blocks.has(k))return;const m=new THREE.Mesh(geo,materials[color]||materials[colors[0]]);m.position.set(x,y,z);m.userData={x,y,z};scene.add(m);blocks.set(k,m);}
      function remove(m){if(!m)return;scene.remove(m);blocks.delete(key(m.userData.x,m.userData.y,m.userData.z));}
      function clearWorld(){for(const m of blocks.values())scene.remove(m);blocks.clear();for(let x=-9;x<=9;x++)for(let z=-9;z<=9;z++){put(x,-1,z,colors[1]);put(x,0,z,colors[0]);}for(let x=-4;x<=-2;x++)for(let y=1;y<=3;y++)put(x,y,-4,colors[2]);for(let y=1;y<=3;y++)put(4,y,-2,colors[3]);put(4,4,-2,colors[0]);}
      clearWorld();
      // Block-built Roblox-style player avatar.
      const player=new THREE.Group();scene.add(player);
      const avatarStyle=__AVATAR_STYLE__;
      const skin=new THREE.MeshLambertMaterial({color:avatarStyle.skin});
      const shirt=new THREE.MeshLambertMaterial({color:avatarStyle.shirt});
      const pants=new THREE.MeshLambertMaterial({color:avatarStyle.pants});
      const shoeMat=new THREE.MeshLambertMaterial({color:avatarStyle.shoes});
      const hairColors={short_black:0x202027,short_brown:0x65432d,blond:0xe7c45b,spiky:0x202027,long_purple:0x7546a8,red:0xb83232};
      const hairMat=new THREE.MeshLambertMaterial({color:hairColors[avatarStyle.hair]||0x202027});
      const hatMat=new THREE.MeshLambertMaterial({color:avatarStyle.hat==='crown'?0xf2c232:avatarStyle.hat==='wizard'?0x523e91:0xd34b3e});
      const avatarParts=[];
      function avatarBox(w,h,d,mat,x,y,z,limb=false){
        const pivot=new THREE.Group();pivot.position.set(x,y,z);player.add(pivot);
        const mesh=new THREE.Mesh(new THREE.BoxGeometry(w,h,d),mat);mesh.position.y=limb?-h/2:0;pivot.add(mesh);
        if(limb)avatarParts.push(pivot);return pivot;
      }
      avatarBox(.72,.85,.38,shirt,0,1.25,0);
      avatarBox(.55,.55,.55,skin,0,2.0,0);
      avatarBox(.28,.85,.3,skin,-.52,1.55,0,true);
      avatarBox(.28,.85,.3,skin,.52,1.55,0,true);
      avatarBox(.32,.9,.34,pants,-.2,.9,0,true);
      avatarBox(.32,.9,.34,pants,.2,.9,0,true);
      avatarBox(.36,.2,.42,shoeMat,-.2,.42,.035);avatarBox(.36,.2,.42,shoeMat,.2,.42,.035);
      if(avatarStyle.hair!=='none'){
        if(avatarStyle.hair==='spiky'){for(let i=-2;i<=2;i++){const q=new THREE.Mesh(new THREE.ConeGeometry(.13,.38,4),hairMat);q.position.set(i*.13,2.34,0);player.add(q);}avatarBox(.58,.16,.57,hairMat,0,2.25,0);}
        else if(avatarStyle.hair==='long_purple'){avatarBox(.62,.18,.6,hairMat,0,2.27,0);avatarBox(.13,.65,.18,hairMat,-.27,1.95,0);avatarBox(.13,.65,.18,hairMat,.27,1.95,0);}
        else {avatarBox(.59,.18,.58,hairMat,0,2.27,0);avatarBox(.58,.12,.18,hairMat,0,2.18,-.2);}
      }
      if(avatarStyle.hat==='crown'){const b=new THREE.Mesh(new THREE.BoxGeometry(.62,.12,.58),hatMat);b.position.set(0,2.34,0);player.add(b);for(let i=-1;i<=1;i++){const q=new THREE.Mesh(new THREE.ConeGeometry(.11,.28,4),hatMat);q.position.set(i*.22,2.52,0);player.add(q);}}
      else if(avatarStyle.hat==='cap'){avatarBox(.64,.13,.62,hatMat,0,2.31,0);avatarBox(.72,.07,.32,hatMat,0,2.25,.3);}
      else if(avatarStyle.hat==='wizard'){const q=new THREE.Mesh(new THREE.ConeGeometry(.34,.78,5),hatMat);q.position.set(0,2.65,0);player.add(q);}
      const eyeMat=new THREE.MeshLambertMaterial({color:avatarStyle.accessory==='glasses'?0x111827:0x24232a});
      const eyeSize=avatarStyle.eyes==='big'?.075:.045;
      for(const x of [-.13,.13]){const q=new THREE.Mesh(new THREE.SphereGeometry(eyeSize,8,8),eyeMat);q.position.set(x,2.02,.285);player.add(q);}
      if(avatarStyle.accessory==='glasses'||avatarStyle.accessory==='spectacles'){const f=new THREE.MeshLambertMaterial({color:avatarStyle.accessory==='glasses'?0x17202a:0x555555});for(const x of [-.13,.13]){const q=new THREE.Mesh(new THREE.BoxGeometry(.2,.15,.035),f);q.position.set(x,2.02,.31);player.add(q);}const b=new THREE.Mesh(new THREE.BoxGeometry(.1,.035,.035),f);b.position.set(0,2.02,.31);player.add(b);}
      let playerX=0,playerZ=7,playerY=.05,vy=0,onGround=true;
      let yaw=0,pitch=-.18,cameraDistance=5;const keys={};
      function look(){camera.rotation.order='YXZ';camera.rotation.y=yaw;camera.rotation.x=pitch;}
      function syncCamera(){
        const back=new THREE.Vector3(Math.sin(yaw),0,Math.cos(yaw));
        camera.position.set(playerX+back.x*cameraDistance,playerY+2.0+cameraDistance*.2,playerZ+back.z*cameraDistance);
        look();
      }
      player.position.set(playerX,playerY,playerZ);
      syncCamera();
      // Drag the mouse to look around. This works inside Streamlit's embedded iframe without pointer lock.
      let dragging=false,dragMoved=false,lastPointerX=0,lastPointerY=0;
      renderer.domElement.style.touchAction='none';
      renderer.domElement.addEventListener('wheel',e=>{
        e.preventDefault();
        cameraDistance=Math.max(2.5,Math.min(20,cameraDistance+Math.sign(e.deltaY)*.9));
        syncCamera();
      },{passive:false});
      renderer.domElement.tabIndex=0;
      renderer.domElement.style.outline='none';
      renderer.domElement.addEventListener('pointerdown',e=>{
        if(e.button!==0 && e.button!==2)return;
        renderer.domElement.focus();
        dragging=true;dragMoved=false;lastPointerX=e.clientX;lastPointerY=e.clientY;
        renderer.domElement.setPointerCapture?.(e.pointerId);
        e.preventDefault();
      });
      renderer.domElement.addEventListener('pointermove',e=>{
        if(!dragging)return;
        const dx=e.clientX-lastPointerX,dy=e.clientY-lastPointerY;
        if(Math.abs(dx)+Math.abs(dy)>2)dragMoved=true;
        yaw-=dx*.006;pitch-=dy*.006;
        pitch=Math.max(-1.45,Math.min(1.45,pitch));look();
        lastPointerX=e.clientX;lastPointerY=e.clientY;
        e.preventDefault();
      });
      renderer.domElement.addEventListener('pointerup',e=>{
        if(!dragging)return;
        dragging=false;
        if(!dragMoved){
          if(e.button===0)placeBlockAt(e);
          else if(e.button===2)removeTarget();
        }
        e.preventDefault();
      });
      renderer.domElement.addEventListener('pointercancel',()=>{dragging=false;});
      renderer.domElement.addEventListener('contextmenu',e=>e.preventDefault());
      window.addEventListener('keydown',e=>{
        if(['Space','ArrowUp','ArrowDown','ArrowLeft','ArrowRight'].includes(e.code)){
          keys[e.code]=true;e.preventDefault();
        }
      });
      window.addEventListener('keyup',e=>{keys[e.code]=false;});
      window.addEventListener('blur',()=>{Object.keys(keys).forEach(k=>keys[k]=false);});
      function collides(x,z){
        const radius=.34,bodyBottom=playerY+.45,bodyTop=playerY+2.25;
        for(const m of blocks.values()){
          const p=m.position;
          if(Math.abs(x-p.x)<.5+radius && Math.abs(z-p.z)<.5+radius &&
             bodyTop>p.y-.5 && bodyBottom<p.y+.5) return true;
        }
        return false;
      }
      function target(){ray.setFromCamera(center,camera);const hits=ray.intersectObjects([...blocks.values()],false);return hits.length&&hits[0].distance<7?hits[0]:null;}
      function placeBlock(){
        const h=target();
        if(h){const p=h.object.position.clone().add(h.face.normal);put(Math.round(p.x),Math.round(p.y),Math.round(p.z),selected);status.textContent='הבלוק נוסף!';}
        else {const dir=new THREE.Vector3(-Math.sin(yaw),0,-Math.cos(yaw));const x=Math.round(camera.position.x+dir.x*3),z=Math.round(camera.position.z+dir.z*3);put(x,1,z,selected);status.textContent='הבלוק נוסף מולך!';}
      }
      function placeBlockAt(event){
        const rect=renderer.domElement.getBoundingClientRect();
        const pointer=new THREE.Vector2(
          ((event.clientX-rect.left)/rect.width)*2-1,
          -((event.clientY-rect.top)/rect.height)*2+1
        );
        ray.setFromCamera(pointer,camera);
        const hits=ray.intersectObjects([...blocks.values()],false);
        if(hits.length){
          const hit=hits[0];
          const p=hit.object.position.clone().add(hit.face.normal);
          put(Math.round(p.x),Math.round(p.y),Math.round(p.z),selected);
          status.textContent='הבלוק נוצר במקום שעליו לחצת!';
          return;
        }
        // If the click points at empty space, place the block on the ground plane at that screen position.
        const ground=new THREE.Plane(new THREE.Vector3(0,1,0),-.5);
        const point=new THREE.Vector3();
        if(ray.ray.intersectPlane(ground,point) && Math.abs(point.x)<=9.5 && Math.abs(point.z)<=9.5){
          put(Math.round(point.x),1,Math.round(point.z),selected);
          status.textContent='הבלוק נוצר במקום שעליו לחצת!';
        }else{
          status.textContent='אין משטח פנוי במקום הזה. לחץ על הקרקע או על צד של בלוק.';
        }
      }
      function removeTarget(){const h=target();if(!h){status.textContent='כוון למרכז בלוק קרוב כדי להסיר אותו.';return;}remove(h.object);status.textContent='הבלוק הוסר.';}
      document.getElementById('add-block').onclick=placeBlock;
      document.getElementById('remove-block').onclick=removeTarget;

      document.querySelectorAll('#voxel-game .move').forEach(b=>{
        const code=b.dataset.key;
        const start=e=>{e.preventDefault();keys[code]=true;};
        const stop=e=>{e.preventDefault();keys[code]=false;};
        b.addEventListener('pointerdown',start);b.addEventListener('pointerup',stop);
        b.addEventListener('pointerleave',stop);b.addEventListener('pointercancel',stop);
      });
      document.getElementById('reset-world').onclick=()=>{clearWorld();playerX=0;playerZ=7;playerY=.05;vy=0;onGround=true;yaw=0;pitch=-.18;player.position.set(playerX,playerY,playerZ);syncCamera();status.textContent='העולם נבנה מחדש.';};
      document.querySelectorAll('#voxel-game .block').forEach((b,i)=>{if(i===0)b.classList.add('selected');b.onclick=()=>{selected=b.dataset.color;document.querySelectorAll('#voxel-game .block').forEach(x=>x.classList.remove('selected'));b.classList.add('selected');status.textContent='בלוק נבחר: '+b.textContent.trim();};});
      let last=performance.now();function animate(now){requestAnimationFrame(animate);const dt=Math.min((now-last)/1000,.05);last=now;
        const forward=new THREE.Vector3(-Math.sin(yaw),0,-Math.cos(yaw)),right=new THREE.Vector3(Math.cos(yaw),0,-Math.sin(yaw));const move=new THREE.Vector3();
        if(keys.KeyW||keys.ArrowUp)move.add(forward);if(keys.KeyS||keys.ArrowDown)move.sub(forward);if(keys.KeyD||keys.ArrowRight)move.add(right);if(keys.KeyA||keys.ArrowLeft)move.sub(right);
        let walking=false;
        if(move.lengthSq()){
          walking=true;move.normalize().multiplyScalar(5*dt);
          const nx=Math.max(-10,Math.min(10,playerX+move.x)),nz=Math.max(-10,Math.min(10,playerZ+move.z));
          if(!collides(nx,playerZ))playerX=nx;
          if(!collides(playerX,nz))playerZ=nz;
          player.rotation.y=Math.atan2(-move.x,-move.z);
        }
        if(keys.Space&&onGround){vy=6;onGround=false;}
        const previousFeet=playerY+.45;
        vy-=16*dt;
        playerY+=vy*dt;
        onGround=false;
        // Land on the highest block crossed while falling, not just on the world floor.
        if(vy<=0){
          const nextFeet=playerY+.45;
          let landingTop=null;
          for(const m of blocks.values()){
            const p=m.position;
            const overlapsXZ=Math.abs(playerX-p.x)<.5+.34 && Math.abs(playerZ-p.z)<.5+.34;
            const top=p.y+.5;
            if(overlapsXZ && previousFeet>=top-.03 && nextFeet<=top && (landingTop===null||top>landingTop)){
              landingTop=top;
            }
          }
          if(landingTop!==null){
            playerY=landingTop-.45;
            vy=0;
            onGround=true;
          }
        }
        if(playerY<.05){playerY=.05;vy=0;onGround=true;}
        player.position.set(playerX,playerY,playerZ);
        avatarParts.forEach((part,i)=>{part.rotation.x=walking&&onGround?Math.sin(now*.012+(i%2)*Math.PI)*.55:0;});
        syncCamera();
        renderer.render(scene,camera);
      }requestAnimationFrame(animate);
      new ResizeObserver(()=>{const w=host.clientWidth,h=host.clientHeight;camera.aspect=w/h;camera.updateProjectionMatrix();renderer.setSize(w,h);}).observe(host);
    })();
    </script>
    """
    components.html(game_html, height=650, scrolling=False)

def render_livekit_call(room_name, call_kind, current_user):
    """Render an authenticated LiveKit room inside the chat."""
    try:
        livekit_url, access_token, display_name = db.create_livekit_participant_token(
            current_user, room_name
        )
    except Exception:
        logger.exception("Could not create LiveKit participant token")
        st.error("לא ניתן להתחבר לשיחה כרגע. בדוק את הגדרות LiveKit ב־Streamlit Secrets.")
        return

    voice_only = call_kind == "voice"
    page = f"""
    <!doctype html>
    <html>
    <head>
      <meta name="viewport" content="width=device-width, initial-scale=1">
      <script src="https://cdn.jsdelivr.net/npm/livekit-client/dist/livekit-client.umd.min.js"></script>
      <style>
        body {{ margin:0; font-family:Arial,sans-serif; color:#17202a; }}
        .shell {{ border:1px solid #d7dce2; border-radius:14px; padding:12px; }}
        .videos {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr)); gap:10px; }}
        video {{ width:100%; max-height:340px; background:#101820; border-radius:10px; object-fit:contain; }}
        .controls {{ display:flex; flex-wrap:wrap; gap:8px; justify-content:center; margin-top:12px; }}
        button {{ border:0; border-radius:9px; padding:10px 14px; cursor:pointer; background:#e8eef2; font-size:14px; }}
        button.primary {{ background:#1769aa; color:white; }}
        button.danger {{ background:#c62828; color:white; }}
        #status {{ text-align:center; margin:8px 0 12px; }}
        #remote audio {{ display:none; }}
      </style>
    </head>
    <body>
      <div class="shell">
        <div id="status">מוכן להצטרפות לשיחה</div>
        <div class="videos">
          <div id="local"><div><b>את/ה</b></div></div>
          <div id="remote"><div><b>משתתפים</b></div></div>
        </div>
        <div class="controls">
          <button id="join" class="primary">הצטרף לשיחה</button>
          <button id="mic" disabled>🎙️ השתק מיקרופון</button>
          <button id="camera" disabled>{'📷 הפעל מצלמה' if voice_only else '📷 כבה מצלמה'}</button>
          <button id="leave" class="danger" disabled>סיים שיחה</button>
        </div>
      </div>
      <script>
      (() => {{
        const url = {json.dumps(livekit_url)};
        const token = {json.dumps(access_token)};
        const voiceOnly = {str(voice_only).lower()};
        const statusEl = document.getElementById('status');
        const joinBtn = document.getElementById('join');
        const micBtn = document.getElementById('mic');
        const cameraBtn = document.getElementById('camera');
        const leaveBtn = document.getElementById('leave');
        const localEl = document.getElementById('local');
        const remoteEl = document.getElementById('remote');
        let room = null, micOn = true, cameraOn = !voiceOnly;
        function status(text) {{ statusEl.textContent = text; }}
        function addTrack(track, participant, local=false) {{
          const element = track.attach();
          if (track.kind === 'video') {{
            element.style.width = '100%';
            element.style.maxHeight = '340px';
            element.style.borderRadius = '10px';
            element.autoplay = true;
            element.playsInline = true;
            if (local) element.muted = true;
          }}
          (local ? localEl : remoteEl).appendChild(element);
        }}
        async function join() {{
          if (!window.LivekitClient) {{
            status('טעינת רכיב השיחות נכשלה. רענן את העמוד ונסה שוב.');
            return;
          }}
          joinBtn.disabled = true;
          status('מתחבר לשיחה...');
          try {{
            room = new LivekitClient.Room();
            room.on(LivekitClient.RoomEvent.TrackSubscribed, (track, publication, participant) => {{
              addTrack(track, participant, false);
            }});
            room.on(LivekitClient.RoomEvent.TrackUnsubscribed, (track) => {{
              track.detach().forEach(el => el.remove());
            }});
            room.on(LivekitClient.RoomEvent.ParticipantConnected, p => status('הצטרף/ה: ' + (p.name || 'משתתף')));
            room.on(LivekitClient.RoomEvent.ParticipantDisconnected, () => status('משתתף יצא מהשיחה'));
            room.on(LivekitClient.RoomEvent.Disconnected, () => status('השיחה הסתיימה'));
            await room.connect(url, token);
            await room.localParticipant.setMicrophoneEnabled(true);
            if (!voiceOnly) {{
              await room.localParticipant.setCameraEnabled(true);
              for (const pub of room.localParticipant.videoTrackPublications.values()) {{
                if (pub.track) addTrack(pub.track, room.localParticipant, true);
              }}
            }}
            micOn = true; cameraOn = !voiceOnly;
            micBtn.disabled = false; cameraBtn.disabled = false; leaveBtn.disabled = false;
            micBtn.textContent = '🎙️ השתק מיקרופון';
            cameraBtn.textContent = cameraOn ? '📷 כבה מצלמה' : '📷 הפעל מצלמה';
            status('מחובר לשיחה');
          }} catch (err) {{
            console.error(err);
            status('ההתחברות נכשלה. בדוק הרשאות מיקרופון/מצלמה וחיבור לאינטרנט.');
            joinBtn.disabled = false;
            if (room) {{ try {{ await room.disconnect(); }} catch (_) {{}} room = null; }}
          }}
        }}
        joinBtn.addEventListener('click', join);
        micBtn.addEventListener('click', async () => {{
          if (!room) return;
          micOn = !micOn;
          await room.localParticipant.setMicrophoneEnabled(micOn);
          micBtn.textContent = micOn ? '🎙️ השתק מיקרופון' : '🔇 הפעל מיקרופון';
        }});
        cameraBtn.addEventListener('click', async () => {{
          if (!room) return;
          cameraOn = !cameraOn;
          await room.localParticipant.setCameraEnabled(cameraOn);
          cameraBtn.textContent = cameraOn ? '📷 כבה מצלמה' : '📷 הפעל מצלמה';
          if (!cameraOn) localEl.querySelectorAll('video').forEach(el => el.remove());
          else for (const pub of room.localParticipant.videoTrackPublications.values()) {{
            if (pub.track) addTrack(pub.track, room.localParticipant, true);
          }}
        }});
        leaveBtn.addEventListener('click', async () => {{
          if (room) await room.disconnect();
          room = null;
          joinBtn.disabled = false; micBtn.disabled = true; cameraBtn.disabled = true; leaveBtn.disabled = true;
          localEl.querySelectorAll('video').forEach(el => el.remove());
          remoteEl.querySelectorAll('*').forEach(el => el.remove());
          status('יצאת מהשיחה');
        }});
      }})();
      </script>
    </body>
    </html>
    """
    components.html(page, height=560, scrolling=False)


def render_messages_chat(current_user):
    st.header("💬 צ'אט")
    st.caption("בחר צ'אט ציבורי, פרטי או קבוצה. בקבוצה כל החברים יכולים להתכתב יחד.")

    try:
        users = db.list_chat_users(current_user)
        groups = db.list_user_chat_groups(current_user)
    except Exception:
        logger.exception("Failed to load chat users or groups")
        st.error("לא ניתן לטעון את רשימת המשתמשים או הקבוצות כרגע.")
        return

    user_by_id = {user["id"]: user for user in users}
    chat_options = {"🌐 ציבורי – כולם": "public"}
    for user in users:
        label = (user.get("full_name") or "").strip() or user["email"]
        chat_options[f"👤 {label}"] = f"user:{user['id']}"
    for group in groups:
        chat_options[f"👥 {group['name']}"] = f"group:{group['id']}"

    if st.button("➕ יצירת קבוצה", use_container_width=False):
        st.session_state["show_create_chat_group"] = not st.session_state.get("show_create_chat_group", False)

    if st.session_state.get("show_create_chat_group", False):
        with st.form("create_chat_group_form", clear_on_submit=True):
            st.markdown("**קבוצה חדשה**")
            group_name = st.text_input("שם הקבוצה", placeholder="למשל: המשפחה")
            member_options = [user["id"] for user in users]
            selected_members = st.multiselect(
                "הוסף אנשים לקבוצה",
                options=member_options,
                format_func=lambda user_id: (
                    (user_by_id[user_id].get("full_name") or "").strip()
                    or user_by_id[user_id]["email"]
                ),
            )
            create_group = st.form_submit_button("צור קבוצה")
        if create_group:
            if not group_name.strip():
                st.warning("צריך לתת שם לקבוצה.")
            elif not selected_members:
                st.warning("צריך לבחור לפחות אדם אחד לקבוצה.")
            else:
                try:
                    db.create_chat_group(current_user, group_name, selected_members)
                    st.session_state["show_create_chat_group"] = False
                    st.success("הקבוצה נוצרה בהצלחה!")
                    st.rerun()
                except Exception:
                    logger.exception("Failed to create chat group")
                    st.error("יצירת הקבוצה נכשלה. נסה שוב.")

    selected_label = st.selectbox(
        "לאיזה צ'אט להיכנס?",
        list(chat_options.keys()),
        key="messages_chat_selection",
    )
    selected_chat = chat_options[selected_label]
    group_id = int(selected_chat.split(":", 1)[1]) if selected_chat.startswith("group:") else None
    recipient_id = selected_chat.split(":", 1)[1] if selected_chat.startswith("user:") else None

    if selected_chat == "public":
        st.subheader("🌐 צ'אט ציבורי – כולם")
    elif group_id is not None:
        st.subheader(f"👥 {next((g['name'] for g in groups if int(g['id']) == group_id), 'קבוצה')}")
    else:
        selected_user = user_by_id.get(recipient_id, {})
        st.subheader(f"👤 צ'אט עם {(selected_user.get('full_name') or selected_user.get('email') or 'משתמש')}")

    # שיחות קוליות ווידאו דרך LiveKit.
    if selected_chat != "public":
        call_col, video_col = st.columns(2)
        with call_col:
            start_voice_call = st.button("📞 שיחה קולית", use_container_width=True)
        with video_col:
            start_video_call = st.button("📹 שיחת וידאו", use_container_width=True)

        if start_voice_call or start_video_call:
            room_name = "yoman-yair-" + uuid.uuid4().hex
            call_kind = "voice" if start_voice_call else "video"
            invitation = f"LIVEKIT_CALL|{room_name}|{call_kind}"
            try:
                db.send_chat_message(
                    current_user,
                    recipient_id,
                    invitation,
                    group_id=group_id,
                )
                st.session_state["active_chat_call"] = {
                    "chat": selected_chat,
                    "room": room_name,
                    "kind": call_kind,
                }
                st.rerun()
            except Exception:
                logger.exception("Failed to create LiveKit call invitation")
                st.error("לא ניתן ליצור את הזמנת השיחה כרגע.")

    active_call = st.session_state.get("active_chat_call")
    if active_call and active_call.get("chat") == selected_chat:
        call_title = "קולית" if active_call.get("kind") == "voice" else "וידאו"
        st.markdown(f"### {'📞' if active_call.get('kind') == 'voice' else '📹'} שיחה {call_title}")
        render_livekit_call(active_call["room"], active_call["kind"], current_user)
        if st.button("✖️ סגור תצוגת שיחה", key="close_chat_call"):
            st.session_state.pop("active_chat_call", None)
            st.rerun()

    refresh_col, info_col = st.columns([1, 4])
    with refresh_col:
        if st.button("🔄 רענן הודעות", use_container_width=True):
            st.rerun()
    with info_col:
        st.caption("ההודעות נשמרות וניתן לחזור אליהן בהמשך.")

    try:
        if selected_chat == "public":
            pinned_message = db.load_pinned_public_message()
            if pinned_message:
                st.markdown("### 📌 הודעה קבועה")
                pinned_sender = (pinned_message.get("sender_name") or pinned_message.get("sender_email") or "משתמש").strip()
                with st.container(border=True):
                    st.markdown(f"**📌 {pinned_sender}**")
                    st.markdown(pinned_message["message"])
                    st.caption(pinned_message["created_at"].replace("T", " ")[:16])
                st.divider()

        chat_messages = db.load_chat_messages(current_user, recipient_id, group_id=group_id)
        for message in chat_messages:
            sender = message.get("sender_email", "")
            sender_name = (message.get("sender_name") or sender or "משתמש").strip()
            st.markdown(f"**👤 {sender_name}**")
            with st.chat_message("user", avatar="👤"):
                body = str(message["message"])
                if body.startswith("LIVEKIT_CALL|"):
                    parts = body.split("|", 2)
                    if len(parts) == 3 and parts[2] in {"voice", "video"}:
                        room_name, call_kind = parts[1], parts[2]
                        label = "שיחה קולית" if call_kind == "voice" else "שיחת וידאו"
                        st.markdown(f"📞 **הוזמנת ל{label}!**")
                        if st.button("הצטרף לשיחה", key=f"join_livekit_{message['id']}"):
                            st.session_state["active_chat_call"] = {
                                "chat": selected_chat,
                                "room": room_name,
                                "kind": call_kind,
                            }
                            st.rerun()
                    else:
                        st.markdown("הזמנת שיחה לא תקינה.")
                else:
                    st.markdown(body)
                st.caption(message["created_at"].replace("T", " ")[:16])
    except Exception:
        logger.exception("Failed to load chat messages")
        st.error("לא ניתן לטעון את ההודעות כרגע.")

    with st.form("send_message_form", clear_on_submit=True):
        message_text = st.text_input("כתוב הודעה", placeholder="ההודעה שלך...")
        if selected_chat == "public":
            send_col, pinned_col = st.columns(2)
            with send_col:
                send_message = st.form_submit_button("שלח 💬", use_container_width=True)
            with pinned_col:
                send_pinned_message = st.form_submit_button("📌 הודעה קבועה", use_container_width=True)
        else:
            send_message = st.form_submit_button("שלח 💬", use_container_width=True)
            send_pinned_message = False

    if send_message or send_pinned_message:
        if not message_text.strip():
            st.warning("נא לכתוב הודעה לפני השליחה.")
        else:
            try:
                if send_pinned_message:
                    db.send_pinned_public_message(current_user, message_text.strip())
                else:
                    db.send_chat_message(
                        current_user,
                        recipient_id,
                        message_text.strip(),
                        group_id=group_id,
                    )
                st.rerun()
            except Exception:
                logger.exception("Failed to send chat message")
                st.error("שליחת ההודעה נכשלה. נסה שוב.")

def render_schedule_chat(current_user):
    is_admin = is_user_admin(current_user)

    # A keyed Streamlit container is fixed to the viewport, including inside tabs.
    st.markdown("""
        <style>
        .st-key-calendar_prompt {
            position: fixed !important;
            left: 50% !important;
            bottom: 0.75rem !important;
            transform: translateX(-50%) !important;
            width: min(48rem, calc(100vw - 2rem)) !important;
            z-index: 99999 !important;
            background: var(--background-color, white) !important;
            padding: 0.55rem 0.7rem !important;
            border: 1px solid var(--secondary-background-color, #ddd) !important;
            border-radius: 0.8rem !important;
            box-shadow: 0 2px 12px rgba(0,0,0,0.12) !important;
        }
        .st-key-calendar_prompt [data-testid="stForm"] {
            border: 0 !important;
            padding: 0 !important;
        }
        section.main .block-container {
            padding-bottom: 7rem !important;
        }
        </style>
    """, unsafe_allow_html=True)

    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

    placeholder = "כתוב כאן (למשל: 'מה יש לכולם מחר?', 'מה יש ל-user@gmail.com היום?' או 'בשלישי ב-16:00 רופא')..." if is_admin else "כתוב כאן (למשל: 'מה יש לי מחר?' או 'בשלישי ב-16:00 רופא')..."
    with st.container(key="calendar_prompt"):
        with st.form("calendar_chat_prompt_form", clear_on_submit=True):
            prompt = st.text_input("כתוב הודעה", placeholder=placeholder, label_visibility="collapsed")
            submitted = st.form_submit_button("שלח ➤", use_container_width=True)

    if submitted and prompt:
        clean_prompt = clean_text(prompt)
        st.session_state.messages.append({"role": "user", "content": clean_prompt})
        with st.chat_message("user"):
            st.markdown(clean_prompt)

        if re.search(r"סנייק|snake", clean_prompt, flags=re.IGNORECASE):
            st.session_state.messages.append({"role": "assistant", "content": "🐍 פותח את משחק הסנייק!"})
            with st.chat_message("assistant"):
                st.markdown("🐍 פותח את משחק הסנייק!")
            render_snake_game()
        elif re.search(r"בניה|בנייה|minecraft", clean_prompt, flags=re.IGNORECASE):
            st.session_state.messages.append({"role": "assistant", "content": "🧱 פותח את עולם הבנייה בתלת־ממד!"})
            with st.chat_message("assistant"):
                st.markdown("🧱 פותח את עולם הבנייה בתלת־ממד!")
            render_build_game(current_user)
        else:
            if "מה יש" in clean_prompt or "?" in clean_prompt:
                response = check_schedule(current_user, clean_prompt)
            else:
                response = add_event(current_user, clean_prompt)

            st.session_state.messages.append({"role": "assistant", "content": response})
            with st.chat_message("assistant"):
                st.markdown(response)

def render_admin_panel(current_user):
    users_df = get_all_users_df()

    st.divider()
    st.subheader("🔁 ניהול אירועים קבועים")
    st.caption("אירועים קבועים מוגדרים למשתמש מסוים וחוזרים מדי שבוע ביום ובשעה שנבחרו.")

    day_options = list(DAYS_MAP.keys())
    try:
        recurring_rows = db.list_recurring_events()
    except Exception:
        logger.exception("Failed to load recurring events for admin")
        recurring_rows = []
        st.error("לא ניתן לטעון את רשימת האירועים הקבועים.")

    with st.form("add_recurring_event_form", clear_on_submit=True):
        st.markdown("**הוספת אירוע קבוע**")
        recurring_user = st.selectbox(
            "למי מיועד האירוע?",
            users_df["email"].tolist(),
            key="new_recurring_user",
        )
        recurring_day = st.selectbox("יום בשבוע", day_options, key="new_recurring_day")
        recurring_time = st.time_input("שעה", value=datetime.strptime("09:00", "%H:%M").time(), key="new_recurring_time")
        recurring_description = st.text_input("תיאור האירוע", key="new_recurring_description")
        add_recurring = st.form_submit_button("הוסף אירוע קבוע")

        if add_recurring:
            if not recurring_user or not recurring_description.strip():
                st.warning("יש לבחור משתמש ולהזין תיאור לאירוע.")
            else:
                try:
                    db.add_recurring_event(
                        recurring_user,
                        recurring_day,
                        recurring_time.strftime("%H:%M"),
                        clean_text(recurring_description),
                    )
                    st.success("האירוע הקבוע נוסף בהצלחה.")
                    st.rerun()
                except Exception:
                    logger.exception("Failed to add recurring event")
                    st.error("הוספת האירוע הקבוע נכשלה.")

    if recurring_rows:
        st.markdown("**אירועים קבועים קיימים**")
        recurring_df = pd.DataFrame([
            {
                "מזהה": item["id"],
                "משתמש": item["email"],
                "יום": item["day"],
                "שעה": item["time"],
                "תיאור": item["description"],
            }
            for item in recurring_rows
        ])
        st.dataframe(recurring_df, use_container_width=True, hide_index=True)

        recurring_ids = [item["id"] for item in recurring_rows]
        selected_recurring_id = st.selectbox(
            "בחר אירוע לעריכה או למחיקה",
            recurring_ids,
            format_func=lambda event_id: next(
                f'{item["email"]} | {item["day"]} {item["time"]} | {clean_event_description(item["description"])}'
                for item in recurring_rows if item["id"] == event_id
            ),
            key="selected_recurring_event",
        )
        selected_recurring = next(item for item in recurring_rows if item["id"] == selected_recurring_id)
        with st.form("edit_recurring_event_form"):
            st.markdown("**עריכת אירוע קבוע**")
            edit_user = st.selectbox(
                "משתמש",
                users_df["email"].tolist(),
                index=users_df["email"].tolist().index(selected_recurring["email"])
                if selected_recurring["email"] in users_df["email"].tolist() else 0,
            )
            edit_day = st.selectbox(
                "יום בשבוע",
                day_options,
                index=day_options.index(selected_recurring["day"])
                if selected_recurring["day"] in day_options else 0,
            )
            edit_time = st.time_input(
                "שעה",
                value=datetime.strptime(selected_recurring["time"], "%H:%M").time(),
            )
            edit_description = st.text_input("תיאור", value=selected_recurring["description"])
            save_recurring = st.form_submit_button("שמור שינויים")
            delete_recurring = st.form_submit_button("מחק אירוע קבוע")

            if save_recurring:
                if not edit_description.strip():
                    st.warning("יש להזין תיאור לאירוע.")
                else:
                    try:
                        db.update_recurring_event(
                            selected_recurring_id,
                            edit_user,
                            edit_day,
                            edit_time.strftime("%H:%M"),
                            clean_text(edit_description),
                        )
                        st.success("האירוע הקבוע עודכן.")
                        st.rerun()
                    except Exception:
                        logger.exception("Failed to update recurring event")
                        st.error("עדכון האירוע הקבוע נכשל.")
            if delete_recurring:
                try:
                    db.delete_recurring_event(selected_recurring_id)
                    st.success("האירוע הקבוע נמחק.")
                    st.rerun()
                except Exception:
                    logger.exception("Failed to delete recurring event")
                    st.error("מחיקת האירוע הקבוע נכשלה.")
    else:
        st.info("אין עדיין אירועים קבועים במערכת.")

    st.subheader("👥 רשימת משתמשים קיימים")
    if not users_df.empty:
        st.dataframe(users_df[["full_name", "email"]].rename(columns={"full_name": "שם", "email": "אימייל"}), use_container_width=True, hide_index=True)
    else:
        st.info("אין משתמשים רשומים בלשונית users.")

    st.divider()
    st.subheader("➕ הוספת משתמש חדש")
    with st.form("add_user_form", clear_on_submit=True):
        new_name = st.text_input("שם המשתמש:")
        new_u = st.text_input("כתובת אימייל חדשה:")
        new_p = st.text_input("סיסמה למשתמש החדש:", type="password")
        add_btn = st.form_submit_button("הוסף משתמש")

        if add_btn:
            clean_new_u = clean_email(new_u)
            clean_new_p = clean_text(new_p)
            if not clean_text(new_name) or not clean_new_u or "@" not in clean_new_u or not clean_new_p:
                st.warning("יש להזין שם, כתובת אימייל תקינה וסיסמה.")
            else:
                success, msg = create_new_user(clean_new_u, clean_new_p, clean_text(new_name))
                if success:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

    st.divider()
    st.subheader("✏️ עדכון פרטי משתמש")
    st.caption("כתובת האימייל נשארת קבועה. אפשר לעדכן שם, סיסמה או את שניהם.")
    if not users_df.empty:
        name_user = st.selectbox("בחר משתמש לעדכון", users_df["email"].tolist(), key="name_user_email")
        name_rows = users_df[users_df["email"] == name_user]
        current_name = name_rows.iloc[0]["full_name"] if not name_rows.empty else ""
        with st.form("update_user_profile_form"):
            updated_name = st.text_input("שם המשתמש", value=current_name)
            updated_password = st.text_input(
                "סיסמה חדשה (השאר ריק כדי לא לשנות)",
                type="password",
                help="הסיסמה החדשה חייבת להכיל לפחות 6 תווים.",
            )
            update_user_btn = st.form_submit_button("שמור פרטים")
            if update_user_btn:
                if not clean_text(updated_name):
                    st.warning("יש להזין שם.")
                elif updated_password and len(updated_password) < 6:
                    st.warning("הסיסמה חייבת להכיל לפחות 6 תווים.")
                else:
                    try:
                        if not db.update_user_name(name_user, clean_text(updated_name)):
                            st.error("לא ניתן לעדכן את שם המשתמש.")
                        else:
                            if updated_password:
                                db.update_user_password(name_user, updated_password)
                            st.success(
                                "שם המשתמש והסיסמה עודכנו."
                                if updated_password else "שם המשתמש עודכן. הסיסמה נשארה ללא שינוי."
                            )
                            st.rerun()
                    except Exception:
                        logger.exception("Failed to update user profile")
                        st.error("עדכון פרטי המשתמש נכשל.")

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

def add_event(user_email, text):
    target_date, target_time = parse_hebrew_datetime(text)
    if not target_time:
        return "לא זיהיתי שעה. נסה לכתוב למשל: 'ביום חמישי בשעה 17:00 אימון'"
    try:
        db.add_schedule_event(user_email, target_date, target_time, text)
        return f"✅ נשמר בלו״ז שלך: '{text}' (תאריך: {target_date.strftime('%d/%m/%Y')}, שעה: {target_time})"
    except Exception:
        logger.exception("Failed to save event for %s", user_email)
        return "❌ שמירת האירוע נכשלה. נסה שוב מאוחר יותר."


def load_recurring_events(user_email, day_of_week):
    day_names = {v: k for k, v in DAYS_MAP.items()}
    try:
        return db.load_recurring_events(user_email, day_names[day_of_week], day_of_week)
    except Exception:
        logger.exception("Failed to load recurring events")
        st.error("לא ניתן לקרוא את האירועים הקבועים כרגע.")
        raise RuntimeError("Recurring events unavailable")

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
                lines = [f"  - בשעה {e['time']}: {clean_event_description(e['description'])}" for e in u_events]
                user_name_rows = users_df[users_df["email"] == u]
                display_name = user_name_rows.iloc[0]["full_name"] or u
                sections.append(f"**👤 {display_name} ({u}):**\n" + "\n".join(lines))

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
                # חיפוש לפי שם פרטי או תחילת כתובת אימייל.
                search_term = clean_text(extracted_word[1:]).lower()
                users_df = get_all_users_df()
                matches = users_df[
                    users_df["email"].str.startswith(search_term, na=False)
                    | users_df["full_name"].str.lower().str.split().apply(lambda parts: search_term in parts)
                ]
                if len(matches) == 1:
                    target_user = matches.iloc[0]["email"]
                elif len(matches) > 1:
                    names = [f'{row["full_name"] or row["email"]} ({row["email"]})' for _, row in matches.iterrows()]
                    return "מצאתי כמה משתמשים מתאימים. נא לציין אימייל מלא: " + ", ".join(names)
                else:
                    return f"לא נמצא משתמש בשם או באימייל '{search_term}'."

    all_day_events = get_events_for_user_on_date(target_user, target_date, target_time, viewer_is_admin=is_admin)
    users_for_label = get_all_users_df()
    selected_rows = users_for_label[users_for_label["email"] == target_user]
    display_name = (
        str(selected_rows.iloc[0]["full_name"]).strip()
        if not selected_rows.empty and str(selected_rows.iloc[0]["full_name"]).strip()
        else target_user
    )
    owner_label = "לך" if target_user == current_user else f"ל-{display_name}"
    owner_title = "שלך" if target_user == current_user else f"של {display_name}"

    if target_time:
        if not all_day_events:
            return f"אין {owner_label} אירועים בשעה {target_time} ({target_date.strftime('%d/%m/%Y')})."
        return f"📅 האירועים {owner_title} בשעה {target_time}:\n" + "\n".join([f"- {clean_event_description(e['description'])}" for e in all_day_events])

    if not all_day_events:
        return f"אין {owner_label} אירועים מתוכננים ליום זה ({target_date.strftime('%d/%m/%Y')})."
    return f"📅 האירועים {owner_title} ({target_date.strftime('%d/%m/%Y')}):\n" + "\n".join([f"- בשעה {e['time']}: {clean_event_description(e['description'])}" for e in all_day_events])

@st.dialog("🐍 משחק סנייק", width="large")
def render_snake_game():
    st.caption("השתמש בחיצים או במקשי W/A/S/D. בטלפון אפשר להשתמש בכפתורי הכיוון.")
    game_html = r"""
    <div style="font-family:Arial,sans-serif;text-align:center;color:#17202a">
      <div style="font-size:18px;font-weight:700;margin:4px">ניקוד: <span id="score">0</span></div>
      <canvas id="board" width="400" height="400" tabindex="0"
        style="width:min(100%,400px);height:auto;background:#101820;border:3px solid #52616b;border-radius:12px;display:block;margin:8px auto;outline:none"></canvas>
      <div id="status" style="min-height:24px;font-weight:700;margin:6px">לחץ על התחל כדי לשחק</div>
      <button id="start" style="padding:9px 22px;border:0;border-radius:8px;background:#16834a;color:white;font-size:16px;cursor:pointer">התחל / משחק חדש</button>
      <div style="display:grid;grid-template-columns:repeat(3,54px);gap:6px;justify-content:center;margin:12px auto">
        <span></span><button data-dir="up">⬆️</button><span></span>
        <button data-dir="left">⬅️</button><button data-dir="down">⬇️</button><button data-dir="right">➡️</button>
      </div>
      <div style="font-size:12px;color:#52616b">אכול את הריבועים האדומים, צבור נקודות והימנע מהקירות ומהנחש.</div>
    </div>
    <script>
    (() => {
      function saveGameResult(game,score,outcome){try{window.parent.postMessage({type:'yoman_game_result',game:game,score:Number(score||0),outcome:outcome||null,nonce:String(Date.now())},'*')}catch(e){console.error('Could not send game result',e)}}
      const canvas=document.getElementById('board'),ctx=canvas.getContext('2d');
      const scoreEl=document.getElementById('score'),statusEl=document.getElementById('status');
      const startBtn=document.getElementById('start'),cell=20,count=20;
      let snake,food,dir,nextDir,score,timer,running=false;
      function placeFood(){ do {food={x:Math.floor(Math.random()*count),y:Math.floor(Math.random()*count)};} while(snake.some(p=>p.x===food.x&&p.y===food.y));}
      function draw(){
        ctx.fillStyle='#101820';ctx.fillRect(0,0,400,400);
        // עדין של לוח המשחק
        ctx.strokeStyle='rgba(255,255,255,.045)';ctx.lineWidth=1;
        for(let n=1;n<count;n++){ctx.beginPath();ctx.moveTo(n*cell,0);ctx.lineTo(n*cell,400);ctx.stroke();ctx.beginPath();ctx.moveTo(0,n*cell);ctx.lineTo(400,n*cell);ctx.stroke();}
        // תפוח אדום עם גבעול ועלעל
        const fx=food.x*cell+10,fy=food.y*cell+11;
        ctx.save();ctx.translate(fx,fy);
        ctx.fillStyle='#e53935';ctx.beginPath();ctx.arc(-3,1,7,0,Math.PI*2);ctx.arc(4,1,7,0,Math.PI*2);ctx.quadraticCurveTo(8,10,0,10);ctx.quadraticCurveTo(-8,10,-10,2);ctx.fill();
        ctx.strokeStyle='#704321';ctx.lineWidth=2.3;ctx.beginPath();ctx.moveTo(0,-5);ctx.quadraticCurveTo(1,-9,3,-11);ctx.stroke();
        ctx.fillStyle='#63c653';ctx.beginPath();ctx.ellipse(7,-8,5,2.5,-.5,0,Math.PI*2);ctx.fill();
        ctx.restore();
        // גוף הנחש: ריבועים ירוקים; הראש נשאר עגול ומעוצב
        snake.forEach((p,i)=>{
          const x=p.x*cell+10,y=p.y*cell+10;
          if(i===0){
            ctx.fillStyle='#a6e66b';
            ctx.beginPath();ctx.arc(x,y,9,0,Math.PI*2);ctx.fill();
            ctx.strokeStyle='rgba(10,65,25,.55)';ctx.lineWidth=1.2;ctx.stroke();
          }else{
            const size=16;
            ctx.fillStyle=i%2?'#55bd58':'#48aa50';
            ctx.fillRect(x-size/2,y-size/2,size,size);
            ctx.strokeStyle='rgba(10,65,25,.65)';ctx.lineWidth=1.2;
            ctx.strokeRect(x-size/2,y-size/2,size,size);
            ctx.fillStyle='rgba(220,255,190,.28)';
            ctx.fillRect(x-size/2+3,y-size/2+3,3,3);
          }
        });
        // פנים, עיניים ולשון על ראש הנחש
        if(snake.length){
          const h=snake[0],cx=h.x*cell+10,cy=h.y*cell+10;
          const perp={x:-dir.y,y:dir.x};
          for(const side of [-1,1]){
            const ex=cx+dir.x*3+perp.x*side*4,ey=cy+dir.y*3+perp.y*side*4;
            ctx.fillStyle='white';ctx.beginPath();ctx.arc(ex,ey,2.5,0,Math.PI*2);ctx.fill();
            ctx.fillStyle='#142018';ctx.beginPath();ctx.arc(ex+dir.x*.8,ey+dir.y*.8,1.2,0,Math.PI*2);ctx.fill();
          }
          ctx.strokeStyle='#ef6570';ctx.lineWidth=2;ctx.lineCap='round';ctx.beginPath();
          ctx.moveTo(cx+dir.x*8,cy+dir.y*8);ctx.lineTo(cx+dir.x*13-dir.y*2,cy+dir.y*13+dir.x*2);ctx.stroke();
        }
      }
      function end(){running=false;clearInterval(timer);statusEl.textContent='המשחק הסתיים! הניקוד שלך: '+score;saveGameResult('snake',score);}
      function tick(){
        dir=nextDir;const head={x:snake[0].x+dir.x,y:snake[0].y+dir.y};
        if(head.x<0||head.y<0||head.x>=count||head.y>=count||snake.some((p,i)=>i<snake.length-1&&p.x===head.x&&p.y===head.y)){end();return;}
        snake.unshift(head);
        if(head.x===food.x&&head.y===food.y){score+=10;scoreEl.textContent=score;placeFood();}else snake.pop();
        draw();
      }
      function setDir(d){if(!running)return;const map={up:{x:0,y:-1},down:{x:0,y:1},left:{x:-1,y:0},right:{x:1,y:0}};const n=map[d];if(n.x!==-dir.x||n.y!==-dir.y)nextDir=n;}
      function start(){clearInterval(timer);snake=[{x:10,y:10},{x:9,y:10},{x:8,y:10}];dir={x:1,y:0};nextDir=dir;score=0;scoreEl.textContent='0';running=true;statusEl.textContent='בהצלחה!';placeFood();draw();timer=setInterval(tick,125);canvas.focus();}
      document.addEventListener('keydown',e=>{const k=e.key.toLowerCase();const keys={arrowup:'up',w:'up',arrowdown:'down',s:'down',arrowleft:'left',a:'left',arrowright:'right',d:'right'};if(keys[k]){e.preventDefault();setDir(keys[k]);}});
      document.querySelectorAll('[data-dir]').forEach(b=>{b.style.cssText='padding:10px;border:0;border-radius:8px;background:#e8eef2;font-size:18px;cursor:pointer';b.addEventListener('click',()=>setDir(b.dataset.dir));});
      startBtn.addEventListener('click',start);snake=[{x:10,y:10}];food={x:15,y:10};draw();
    })();
    </script>
    """
    components.html(game_html, height=570, scrolling=False)



@st.dialog("🧱 עולם הבנייה בתלת־ממד", width="large")
def render_build_game(current_user):
    try:
        saved_avatar = db.get_avatar(current_user) or {}
        saved_style = saved_avatar.get("style") or {}
    except Exception:
        logger.exception("Could not load avatar for build world")
        saved_avatar, saved_style = {}, {}
    shirt_colors = {"חולצת טי אדומה":"#e34d4d","חולצת טי כחולה":"#2878d0","חולצת פסים":"#f1f3f7","חולצת כדורגל":"#278b55","קפוצ׳ון סגול":"#8054c7","חולצת חלל":"#202b55","חולצת זהב":"#e0ad2e","חולצת שחורה":"#242832","חולצת ורודה":"#e77bb6"}
    pants_colors = {"ג׳ינס כחול":"#315a9b","מכנס שחור":"#252936","מכנס לבן":"#e9edf2","מכנס אדום":"#a9323b","מכנס ירוק":"#39734b"}
    shoe_colors = {"נעליים שחורות":"#252525","נעליים לבנות":"#f5f5f5","נעליים אדומות":"#d64242","נעליים כחולות":"#3478d4"}
    hair_ids = {"ללא שיער":"none","קצר שחור":"short_black","קצר חום":"short_brown","בלונדיני":"blond","קוצים":"spiky","ארוך סגול":"long_purple","אדום":"red"}
    hat_ids = {"ללא כובע":"none","כובע מצחייה":"cap","כתר":"crown","כובע קסמים":"wizard"}
    eye_ids = {"עיניים רגילות":"normal","עיניים גדולות":"big","עיניים שמחות":"happy","עין אחת עצומה":"wink"}
    accessory_ids = {"ללא אביזר":"none","משקפי שמש":"glasses","משקפיים":"spectacles","הילה":"halo"}
    avatar_config = {"skin":saved_avatar.get("color","#f4c7a1"),"shirt":shirt_colors.get(saved_style.get("shirt"),"#2878d0"),"pants":pants_colors.get(saved_style.get("pants"),"#263b70"),"shoes":shoe_colors.get(saved_style.get("shoes"),"#252525"),"hair":hair_ids.get(saved_style.get("hair"),"short_black"),"hat":hat_ids.get(saved_style.get("hat"),"none"),"eyes":eye_ids.get(saved_style.get("eyes"),"normal"),"accessory":accessory_ids.get(saved_style.get("accessory"),"none")}
    st.caption("גרור את העכבר בתוך העולם כדי להסתכל לצדדים ולמעלה/למטה. לחיצה קצרה מוסיפה בלוק, לחיצה ימנית מסירה. תנועה: החיצים או W/A/S/D, קפיצה: רווח.")
    game_html = r"""
    <div id="voxel-shell" style="font-family:Arial,sans-serif;color:#17202a;text-align:center">
      <div id="voxel-game">
      <div style="display:flex;justify-content:center;align-items:center;gap:8px;flex-wrap:wrap;margin:5px 0 9px">
        <strong>🧱 Minecraft</strong>
      </div>
      <div style="display:flex;gap:7px;justify-content:center;flex-wrap:wrap;margin:5px 0 9px">
        <button class="block" data-color="#4caf50">🟩 דשא</button>
        <button class="block" data-color="#8b5a2b">🟫 אדמה</button>
        <button class="block" data-color="#888f98">⬜ אבן</button>
        <button class="block" data-color="#a66a32">🪵 עץ</button>
        <button class="block" data-color="#e0c04e">🟨 חול</button>
      </div>
      <div style="position:relative;width:100%;height: min(58vh,520px);min-height:330px;background:#9bd7f5;border-radius:10px;overflow:hidden">
        <div id="view" style="width:100%;height:100%;cursor:crosshair"></div>
        <div style="position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);color:white;font-size:23px;text-shadow:0 1px 3px #000;pointer-events:none">+</div>
        <div style="position:absolute;left:8px;top:8px;background:#0008;color:white;padding:5px 8px;border-radius:6px;font-size:12px">לחץ על העולם לנעילת העכבר · Esc לשחרור</div>
      </div>
      <div style="display:flex;justify-content:center;gap:9px;flex-wrap:wrap;margin:10px">
        <button id="add-block">＋ הוסף בלוק</button><button id="remove-block">－ הסר בלוק</button><button id="reset-world">↻ עולם חדש</button>
      </div>
      <div style="display:flex;justify-content:center;align-items:center;gap:8px;flex-wrap:wrap;margin:8px">
        <button class="move" data-key="KeyW">⬆ קדימה</button>
        <button class="move" data-key="KeyA">⬅ שמאלה</button>
        <button class="move" data-key="KeyS">⬇ אחורה</button>
        <button class="move" data-key="KeyD">➡ ימינה</button>
        <button class="move" data-key="Space">⤒ קפיצה</button>
      </div>
      <div id="game-status" style="font-size:13px;color:#52616b">בלוק נבחר: דשא</div>
      </div>
    </div>
    <style>
      #voxel-shell button{border:0;border-radius:7px;padding:8px 12px;background:#e7edf1;cursor:pointer;font-weight:600}
      #voxel-game button{border:0;border-radius:7px;padding:8px 12px;background:#e7edf1;cursor:pointer;font-weight:600}
      #voxel-game button.selected{background:#267a45;color:white;outline:2px solid #174d2b}
      #voxel-game #add-block{background:#218849;color:white}#voxel-game #remove-block{background:#b9473f;color:white}
    </style>
    <script src="https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js"></script>
    <script>
    (()=>{
      const host=document.getElementById('view'),status=document.getElementById('game-status');
      if(!window.THREE){status.textContent='לא ניתן לטעון את מנוע התלת־ממד. בדוק חיבור לאינטרנט ורענן.';return;}
      const scene=new THREE.Scene();scene.background=new THREE.Color(0x9bd7f5);scene.fog=new THREE.Fog(0x9bd7f5,18,42);
      const camera=new THREE.PerspectiveCamera(72,host.clientWidth/host.clientHeight,.1,100);camera.position.set(8,3.2,13);
      const renderer=new THREE.WebGLRenderer({antialias:true});renderer.setPixelRatio(Math.min(devicePixelRatio,2));renderer.setSize(host.clientWidth,host.clientHeight);renderer.shadowMap.enabled=true;host.appendChild(renderer.domElement);
      scene.add(new THREE.HemisphereLight(0xffffff,0x71845d,1.5));const sun=new THREE.DirectionalLight(0xffffff,1.1);sun.position.set(8,18,10);scene.add(sun);
      const materials={};const colors=['#4caf50','#8b5a2b','#888f98','#a66a32','#e0c04e'];let selected=colors[0];
      colors.forEach(c=>materials[c]=new THREE.MeshLambertMaterial({color:c}));
      const geo=new THREE.BoxGeometry(1,1,1),blocks=new Map(),ray=new THREE.Raycaster(),center=new THREE.Vector2(0,0);
      function key(x,y,z){return x+','+y+','+z;}
      function put(x,y,z,color){const k=key(x,y,z);if(blocks.has(k))return;const m=new THREE.Mesh(geo,materials[color]||materials[colors[0]]);m.position.set(x,y,z);m.userData={x,y,z};scene.add(m);blocks.set(k,m);}
      function remove(m){if(!m)return;scene.remove(m);blocks.delete(key(m.userData.x,m.userData.y,m.userData.z));}
      function clearWorld(){for(const m of blocks.values())scene.remove(m);blocks.clear();for(let x=-9;x<=9;x++)for(let z=-9;z<=9;z++){put(x,-1,z,colors[1]);put(x,0,z,colors[0]);}for(let x=-4;x<=-2;x++)for(let y=1;y<=3;y++)put(x,y,-4,colors[2]);for(let y=1;y<=3;y++)put(4,y,-2,colors[3]);put(4,4,-2,colors[0]);}
      clearWorld();
      // Block-built Roblox-style player avatar.
      const player=new THREE.Group();scene.add(player);
      const skin=new THREE.MeshLambertMaterial({color:0xf2bd91});
      const shirt=new THREE.MeshLambertMaterial({color:0x2878d0});
      const pants=new THREE.MeshLambertMaterial({color:0x263b70});
      const avatarParts=[];
      function avatarBox(w,h,d,mat,x,y,z,limb=false){
        const pivot=new THREE.Group();pivot.position.set(x,y,z);player.add(pivot);
        const mesh=new THREE.Mesh(new THREE.BoxGeometry(w,h,d),mat);mesh.position.y=limb?-h/2:0;pivot.add(mesh);
        if(limb)avatarParts.push(pivot);return pivot;
      }
      avatarBox(.72,.85,.38,shirt,0,1.25,0);
      avatarBox(.55,.55,.55,skin,0,2.0,0);
      avatarBox(.28,.85,.3,skin,-.52,1.55,0,true);
      avatarBox(.28,.85,.3,skin,.52,1.55,0,true);
      avatarBox(.32,.9,.34,pants,-.2,.9,0,true);
      avatarBox(.32,.9,.34,pants,.2,.9,0,true);
      let playerX=0,playerZ=7,playerY=.05,vy=0,onGround=true;
      let yaw=0,pitch=-.18,cameraDistance=5;const keys={};
      function look(){camera.rotation.order='YXZ';camera.rotation.y=yaw;camera.rotation.x=pitch;}
      function syncCamera(){
        const back=new THREE.Vector3(Math.sin(yaw),0,Math.cos(yaw));
        camera.position.set(playerX+back.x*cameraDistance,playerY+2.0+cameraDistance*.2,playerZ+back.z*cameraDistance);
        look();
      }
      player.position.set(playerX,playerY,playerZ);
      syncCamera();
      // Drag the mouse to look around. This works inside Streamlit's embedded iframe without pointer lock.
      let dragging=false,dragMoved=false,lastPointerX=0,lastPointerY=0;
      renderer.domElement.style.touchAction='none';
      renderer.domElement.addEventListener('wheel',e=>{
        e.preventDefault();
        cameraDistance=Math.max(2.5,Math.min(20,cameraDistance+Math.sign(e.deltaY)*.9));
        syncCamera();
      },{passive:false});
      renderer.domElement.tabIndex=0;
      renderer.domElement.style.outline='none';
      renderer.domElement.addEventListener('pointerdown',e=>{
        if(e.button!==0 && e.button!==2)return;
        renderer.domElement.focus();
        dragging=true;dragMoved=false;lastPointerX=e.clientX;lastPointerY=e.clientY;
        renderer.domElement.setPointerCapture?.(e.pointerId);
        e.preventDefault();
      });
      renderer.domElement.addEventListener('pointermove',e=>{
        if(!dragging)return;
        const dx=e.clientX-lastPointerX,dy=e.clientY-lastPointerY;
        if(Math.abs(dx)+Math.abs(dy)>2)dragMoved=true;
        yaw-=dx*.006;pitch-=dy*.006;
        pitch=Math.max(-1.45,Math.min(1.45,pitch));look();
        lastPointerX=e.clientX;lastPointerY=e.clientY;
        e.preventDefault();
      });
      renderer.domElement.addEventListener('pointerup',e=>{
        if(!dragging)return;
        dragging=false;
        if(!dragMoved){
          if(e.button===0)placeBlockAt(e);
          else if(e.button===2)removeTarget();
        }
        e.preventDefault();
      });
      renderer.domElement.addEventListener('pointercancel',()=>{dragging=false;});
      renderer.domElement.addEventListener('contextmenu',e=>e.preventDefault());
      window.addEventListener('keydown',e=>{
        if(['Space','ArrowUp','ArrowDown','ArrowLeft','ArrowRight'].includes(e.code)){
          keys[e.code]=true;e.preventDefault();
        }
      });
      window.addEventListener('keyup',e=>{keys[e.code]=false;});
      window.addEventListener('blur',()=>{Object.keys(keys).forEach(k=>keys[k]=false);});
      function collides(x,z){
        const radius=.34,bodyBottom=playerY+.45,bodyTop=playerY+2.25;
        for(const m of blocks.values()){
          const p=m.position;
          if(Math.abs(x-p.x)<.5+radius && Math.abs(z-p.z)<.5+radius &&
             bodyTop>p.y-.5 && bodyBottom<p.y+.5) return true;
        }
        return false;
      }
      function target(){ray.setFromCamera(center,camera);const hits=ray.intersectObjects([...blocks.values()],false);return hits.length&&hits[0].distance<7?hits[0]:null;}
      function placeBlock(){
        const h=target();
        if(h){const p=h.object.position.clone().add(h.face.normal);put(Math.round(p.x),Math.round(p.y),Math.round(p.z),selected);status.textContent='הבלוק נוסף!';}
        else {const dir=new THREE.Vector3(-Math.sin(yaw),0,-Math.cos(yaw));const x=Math.round(camera.position.x+dir.x*3),z=Math.round(camera.position.z+dir.z*3);put(x,1,z,selected);status.textContent='הבלוק נוסף מולך!';}
      }
      function placeBlockAt(event){
        const rect=renderer.domElement.getBoundingClientRect();
        const pointer=new THREE.Vector2(
          ((event.clientX-rect.left)/rect.width)*2-1,
          -((event.clientY-rect.top)/rect.height)*2+1
        );
        ray.setFromCamera(pointer,camera);
        const hits=ray.intersectObjects([...blocks.values()],false);
        if(hits.length){
          const hit=hits[0];
          const p=hit.object.position.clone().add(hit.face.normal);
          put(Math.round(p.x),Math.round(p.y),Math.round(p.z),selected);
          status.textContent='הבלוק נוצר במקום שעליו לחצת!';
          return;
        }
        // If the click points at empty space, place the block on the ground plane at that screen position.
        const ground=new THREE.Plane(new THREE.Vector3(0,1,0),-.5);
        const point=new THREE.Vector3();
        if(ray.ray.intersectPlane(ground,point) && Math.abs(point.x)<=9.5 && Math.abs(point.z)<=9.5){
          put(Math.round(point.x),1,Math.round(point.z),selected);
          status.textContent='הבלוק נוצר במקום שעליו לחצת!';
        }else{
          status.textContent='אין משטח פנוי במקום הזה. לחץ על הקרקע או על צד של בלוק.';
        }
      }
      function removeTarget(){const h=target();if(!h){status.textContent='כוון למרכז בלוק קרוב כדי להסיר אותו.';return;}remove(h.object);status.textContent='הבלוק הוסר.';}
      document.getElementById('add-block').onclick=placeBlock;
      document.getElementById('remove-block').onclick=removeTarget;

      document.querySelectorAll('#voxel-game .move').forEach(b=>{
        const code=b.dataset.key;
        const start=e=>{e.preventDefault();keys[code]=true;};
        const stop=e=>{e.preventDefault();keys[code]=false;};
        b.addEventListener('pointerdown',start);b.addEventListener('pointerup',stop);
        b.addEventListener('pointerleave',stop);b.addEventListener('pointercancel',stop);
      });
      document.getElementById('reset-world').onclick=()=>{clearWorld();playerX=0;playerZ=7;playerY=.05;vy=0;onGround=true;yaw=0;pitch=-.18;player.position.set(playerX,playerY,playerZ);syncCamera();status.textContent='העולם נבנה מחדש.';};
      document.querySelectorAll('#voxel-game .block').forEach((b,i)=>{if(i===0)b.classList.add('selected');b.onclick=()=>{selected=b.dataset.color;document.querySelectorAll('#voxel-game .block').forEach(x=>x.classList.remove('selected'));b.classList.add('selected');status.textContent='בלוק נבחר: '+b.textContent.trim();};});
      let last=performance.now();function animate(now){requestAnimationFrame(animate);const dt=Math.min((now-last)/1000,.05);last=now;
        const forward=new THREE.Vector3(-Math.sin(yaw),0,-Math.cos(yaw)),right=new THREE.Vector3(Math.cos(yaw),0,-Math.sin(yaw));const move=new THREE.Vector3();
        if(keys.KeyW||keys.ArrowUp)move.add(forward);if(keys.KeyS||keys.ArrowDown)move.sub(forward);if(keys.KeyD||keys.ArrowRight)move.add(right);if(keys.KeyA||keys.ArrowLeft)move.sub(right);
        let walking=false;
        if(move.lengthSq()){
          walking=true;move.normalize().multiplyScalar(5*dt);
          const nx=Math.max(-10,Math.min(10,playerX+move.x)),nz=Math.max(-10,Math.min(10,playerZ+move.z));
          if(!collides(nx,playerZ))playerX=nx;
          if(!collides(playerX,nz))playerZ=nz;
          player.rotation.y=Math.atan2(-move.x,-move.z);
        }
        if(keys.Space&&onGround){vy=6;onGround=false;}
        const previousFeet=playerY+.45;
        vy-=16*dt;
        playerY+=vy*dt;
        onGround=false;
        // Land on the highest block crossed while falling, not just on the world floor.
        if(vy<=0){
          const nextFeet=playerY+.45;
          let landingTop=null;
          for(const m of blocks.values()){
            const p=m.position;
            const overlapsXZ=Math.abs(playerX-p.x)<.5+.34 && Math.abs(playerZ-p.z)<.5+.34;
            const top=p.y+.5;
            if(overlapsXZ && previousFeet>=top-.03 && nextFeet<=top && (landingTop===null||top>landingTop)){
              landingTop=top;
            }
          }
          if(landingTop!==null){
            playerY=landingTop-.45;
            vy=0;
            onGround=true;
          }
        }
        if(playerY<.05){playerY=.05;vy=0;onGround=true;}
        player.position.set(playerX,playerY,playerZ);
        avatarParts.forEach((part,i)=>{part.rotation.x=walking&&onGround?Math.sin(now*.012+(i%2)*Math.PI)*.55:0;});
        syncCamera();
        renderer.render(scene,camera);
      }requestAnimationFrame(animate);
      new ResizeObserver(()=>{const w=host.clientWidth,h=host.clientHeight;camera.aspect=w/h;camera.updateProjectionMatrix();renderer.setSize(w,h);}).observe(host);
    })();
    </script>
    """
    game_html = game_html.replace("__AVATAR_STYLE__", json.dumps(avatar_config))
    components.html(game_html, height=650, scrolling=False)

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

        if re.search(r"סנייק|snake", clean_prompt, flags=re.IGNORECASE):
            st.session_state.messages.append({"role": "assistant", "content": "🐍 פותח את משחק הסנייק!"})
            with st.chat_message("assistant"):
                st.markdown("🐍 פותח את משחק הסנייק!")
            render_snake_game()
        elif re.search(r"בניה|בנייה|minecraft", clean_prompt, flags=re.IGNORECASE):
            st.session_state.messages.append({"role": "assistant", "content": "🧱 פותח את עולם הבנייה בתלת־ממד!"})
            with st.chat_message("assistant"):
                st.markdown("🧱 פותח את עולם הבנייה בתלת־ממד!")
            render_build_game(current_user)
        else:
            if "מה יש" in clean_prompt or "?" in clean_prompt:
                response = check_schedule(current_user, clean_prompt)
            else:
                response = add_event(current_user, clean_prompt)

            st.session_state.messages.append({"role": "assistant", "content": response})
            with st.chat_message("assistant"):
                st.markdown(response)

def render_admin_panel(current_user):
    users_df = get_all_users_df()

    st.divider()
    st.subheader("🔁 ניהול אירועים קבועים")
    st.caption("אירועים קבועים מוגדרים למשתמש מסוים וחוזרים מדי שבוע ביום ובשעה שנבחרו.")

    day_options = list(DAYS_MAP.keys())
    try:
        recurring_rows = db.list_recurring_events()
    except Exception:
        logger.exception("Failed to load recurring events for admin")
        recurring_rows = []
        st.error("לא ניתן לטעון את רשימת האירועים הקבועים.")

    with st.form("add_recurring_event_form", clear_on_submit=True):
        st.markdown("**הוספת אירוע קבוע**")
        recurring_user = st.selectbox(
            "למי מיועד האירוע?",
            users_df["email"].tolist(),
            key="new_recurring_user",
        )
        recurring_day = st.selectbox("יום בשבוע", day_options, key="new_recurring_day")
        recurring_time = st.time_input("שעה", value=datetime.strptime("09:00", "%H:%M").time(), key="new_recurring_time")
        recurring_description = st.text_input("תיאור האירוע", key="new_recurring_description")
        add_recurring = st.form_submit_button("הוסף אירוע קבוע")

        if add_recurring:
            if not recurring_user or not recurring_description.strip():
                st.warning("יש לבחור משתמש ולהזין תיאור לאירוע.")
            else:
                try:
                    db.add_recurring_event(
                        recurring_user,
                        recurring_day,
                        recurring_time.strftime("%H:%M"),
                        clean_text(recurring_description),
                    )
                    st.success("האירוע הקבוע נוסף בהצלחה.")
                    st.rerun()
                except Exception:
                    logger.exception("Failed to add recurring event")
                    st.error("הוספת האירוע הקבוע נכשלה.")

    if recurring_rows:
        st.markdown("**אירועים קבועים קיימים**")
        recurring_df = pd.DataFrame([
            {
                "מזהה": item["id"],
                "משתמש": item["email"],
                "יום": item["day"],
                "שעה": item["time"],
                "תיאור": item["description"],
            }
            for item in recurring_rows
        ])
        st.dataframe(recurring_df, use_container_width=True, hide_index=True)

        recurring_ids = [item["id"] for item in recurring_rows]
        selected_recurring_id = st.selectbox(
            "בחר אירוע לעריכה או למחיקה",
            recurring_ids,
            format_func=lambda event_id: next(
                f'{item["email"]} | {item["day"]} {item["time"]} | {clean_event_description(item["description"])}'
                for item in recurring_rows if item["id"] == event_id
            ),
            key="selected_recurring_event",
        )
        selected_recurring = next(item for item in recurring_rows if item["id"] == selected_recurring_id)
        with st.form("edit_recurring_event_form"):
            st.markdown("**עריכת אירוע קבוע**")
            edit_user = st.selectbox(
                "משתמש",
                users_df["email"].tolist(),
                index=users_df["email"].tolist().index(selected_recurring["email"])
                if selected_recurring["email"] in users_df["email"].tolist() else 0,
            )
            edit_day = st.selectbox(
                "יום בשבוע",
                day_options,
                index=day_options.index(selected_recurring["day"])
                if selected_recurring["day"] in day_options else 0,
            )
            edit_time = st.time_input(
                "שעה",
                value=datetime.strptime(selected_recurring["time"], "%H:%M").time(),
            )
            edit_description = st.text_input("תיאור", value=selected_recurring["description"])
            save_recurring = st.form_submit_button("שמור שינויים")
            delete_recurring = st.form_submit_button("מחק אירוע קבוע")

            if save_recurring:
                if not edit_description.strip():
                    st.warning("יש להזין תיאור לאירוע.")
                else:
                    try:
                        db.update_recurring_event(
                            selected_recurring_id,
                            edit_user,
                            edit_day,
                            edit_time.strftime("%H:%M"),
                            clean_text(edit_description),
                        )
                        st.success("האירוע הקבוע עודכן.")
                        st.rerun()
                    except Exception:
                        logger.exception("Failed to update recurring event")
                        st.error("עדכון האירוע הקבוע נכשל.")
            if delete_recurring:
                try:
                    db.delete_recurring_event(selected_recurring_id)
                    st.success("האירוע הקבוע נמחק.")
                    st.rerun()
                except Exception:
                    logger.exception("Failed to delete recurring event")
                    st.error("מחיקת האירוע הקבוע נכשלה.")
    else:
        st.info("אין עדיין אירועים קבועים במערכת.")

    st.subheader("👥 רשימת משתמשים קיימים")
    if not users_df.empty:
        st.dataframe(users_df[["full_name", "email"]].rename(columns={"full_name": "שם", "email": "אימייל"}), use_container_width=True, hide_index=True)
    else:
        st.info("אין משתמשים רשומים בלשונית users.")

    st.divider()
    st.subheader("➕ הוספת משתמש חדש")
    with st.form("add_user_form", clear_on_submit=True):
        new_name = st.text_input("שם המשתמש:")
        new_u = st.text_input("כתובת אימייל חדשה:")
        new_p = st.text_input("סיסמה למשתמש החדש:", type="password")
        add_btn = st.form_submit_button("הוסף משתמש")

        if add_btn:
            clean_new_u = clean_email(new_u)
            clean_new_p = clean_text(new_p)
            if not clean_text(new_name) or not clean_new_u or "@" not in clean_new_u or not clean_new_p:
                st.warning("יש להזין שם, כתובת אימייל תקינה וסיסמה.")
            else:
                success, msg = create_new_user(clean_new_u, clean_new_p, clean_text(new_name))
                if success:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

    st.divider()
    st.subheader("✏️ עדכון פרטי משתמש")
    st.caption("כתובת האימייל נשארת קבועה. אפשר לעדכן שם, סיסמה או את שניהם.")
    if not users_df.empty:
        name_user = st.selectbox("בחר משתמש לעדכון", users_df["email"].tolist(), key="name_user_email")
        name_rows = users_df[users_df["email"] == name_user]
        current_name = name_rows.iloc[0]["full_name"] if not name_rows.empty else ""
        with st.form("update_user_profile_form"):
            updated_name = st.text_input("שם המשתמש", value=current_name)
            updated_password = st.text_input(
                "סיסמה חדשה (השאר ריק כדי לא לשנות)",
                type="password",
                help="הסיסמה החדשה חייבת להכיל לפחות 6 תווים.",
            )
            update_user_btn = st.form_submit_button("שמור פרטים")
            if update_user_btn:
                if not clean_text(updated_name):
                    st.warning("יש להזין שם.")
                elif updated_password and len(updated_password) < 6:
                    st.warning("הסיסמה חייבת להכיל לפחות 6 תווים.")
                else:
                    try:
                        if not db.update_user_name(name_user, clean_text(updated_name)):
                            st.error("לא ניתן לעדכן את שם המשתמש.")
                        else:
                            if updated_password:
                                db.update_user_password(name_user, updated_password)
                            st.success(
                                "שם המשתמש והסיסמה עודכנו."
                                if updated_password else "שם המשתמש עודכן. הסיסמה נשארה ללא שינוי."
                            )
                            st.rerun()
                    except Exception:
                        logger.exception("Failed to update user profile")
                        st.error("עדכון פרטי המשתמש נכשל.")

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
recovery_token = st.query_params.get("token_hash")
recovery_type = st.query_params.get("type")

if recovery_token and recovery_type == "recovery":
    st.title("🔐 איפוס סיסמה")
    st.write("בחר סיסמה חדשה לחשבון שלך.")
    with st.form("complete_password_recovery_form"):
        new_recovery_password = st.text_input("סיסמה חדשה", type="password")
        confirm_recovery_password = st.text_input("אימות סיסמה חדשה", type="password")
        reset_submitted = st.form_submit_button("עדכון סיסמה")
    if reset_submitted:
        if len(new_recovery_password) < 6:
            st.error("הסיסמה חייבת להכיל לפחות 6 תווים.")
        elif new_recovery_password != confirm_recovery_password:
            st.error("הסיסמאות אינן תואמות.")
        else:
            try:
                db.complete_password_recovery(recovery_token, new_recovery_password)
                st.query_params.clear()
                st.success("הסיסמה עודכנה בהצלחה. אפשר להתחבר עם הסיסמה החדשה.")
                st.rerun()
            except Exception:
                logger.exception("Completing password recovery failed")
                st.error("קישור האיפוס אינו תקף או שפג תוקפו. בקש קישור איפוס חדש.")
elif st.session_state.logged_in_user is None:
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
                            st.session_state.app_section = "home"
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

    # Run the global expired-event cleanup once when a manager enters the app.
    if is_admin and st.session_state.get("admin_cleanup_done_user") != current_user:
        st.session_state.admin_cleanup_done_user = current_user
        try:
            now = datetime.now(ISRAEL_TZ)
            db.delete_expired_schedule_events_for_all(
                now.date().isoformat(),
                now.strftime("%H:%M:%S"),
            )
            chat_cutoff = (now - timedelta(days=1)).astimezone(ZoneInfo("UTC")).isoformat()
            db.delete_chat_messages_older_than(chat_cutoff)
            pinned_cutoff = (now - timedelta(days=30)).astimezone(ZoneInfo("UTC")).isoformat()
            db.delete_expired_pinned_chat_messages(pinned_cutoff)
        except Exception:
            logger.exception("Manager global expired data cleanup failed")
            st.error("ניקוי האירועים או הודעות הצ'אט הישנות נכשל.")

    col1, col2 = st.columns([4, 1])
    with col1:
        st.title(f"שלום, {current_user}")
    with col2:
        if st.button("התנתק"):
            st.session_state.logged_in_user = None
            st.session_state.app_section = "home"
            st.session_state.messages = []
            st.session_state.admin_cleanup_done_user = None
            st.rerun()

    # מסך בחירת אזור לאחר ההתחברות
    if st.session_state.app_section == "home":
        st.subheader("לאן תרצה להיכנס?")
        choice_games, choice_calendar, choice_links, choice_chat = st.columns(4)
        with choice_games:
            if st.button("🎮 משחקים", use_container_width=True, type="primary"):
                st.session_state.app_section = "games"
                st.rerun()
        with choice_calendar:
            if st.button("📅 יומן", use_container_width=True, type="primary"):
                st.session_state.app_section = "calendar"
                st.rerun()
        with choice_links:
            if st.button("🔗 קישורים לאתרים", use_container_width=True, type="primary"):
                st.session_state.app_section = "website_links"
                st.rerun()
        with choice_chat:
            if st.button("💬 צ'אט", use_container_width=True, type="primary"):
                st.session_state.app_section = "chat"
                st.rerun()
        if st.button("🎨 עיצוב דמות", use_container_width=True, type="primary"):
            st.session_state.app_section = "avatar"
            st.rerun()

    elif st.session_state.app_section == "avatar":
        if st.button("⬅️ חזרה למסך הבית"):
            st.session_state.app_section = "home"
            st.rerun()
        st.header("🎨 סטודיו לעיצוב הדמות שלי")
        # בטלפונים וברוחב צר יש לאפשר לשמות האפשרויות לרדת לשורה נוספת במקום להיחתך.
        st.markdown("""
            <style>
            div[data-testid="stButton"] button {
                height: auto !important;
                min-height: 48px !important;
                white-space: normal !important;
                padding: 0.45rem 0.35rem !important;
            }
            div[data-testid="stButton"] button p,
            div[data-testid="stButton"] button [data-testid="stMarkdownContainer"] {
                white-space: normal !important;
                overflow: visible !important;
                text-overflow: clip !important;
                overflow-wrap: anywhere !important;
                line-height: 1.25 !important;
            }
            </style>
        """, unsafe_allow_html=True)
        st.caption("בחר כל חלק בדמות — החולצה, המכנסיים, השיער והפנים משתנים בתצוגה המקדימה.")
        try:
            saved_avatar = db.get_avatar(current_user)
            saved_style = saved_avatar.get("style") or {}
            skin_options = {"בהיר": "#f4c7a1", "שזוף": "#c98b62", "כהה": "#80543f", "ורדרד": "#f0b49d", "חום": "#a96f4f"}
            shirt_options = {
                "חולצת טי אדומה": ("#e34d4d", "plain"),
                "חולצת טי כחולה": ("#2878d0", "plain"),
                "חולצת פסים": ("#f1f3f7", "stripes"),
                "חולצת כדורגל": ("#278b55", "sport"),
                "קפוצ׳ון סגול": ("#8054c7", "hoodie"),
                "חולצת חלל": ("#202b55", "space"),
                "חולצת זהב": ("#e0ad2e", "plain"),
                "חולצת שחורה": ("#242832", "plain"),
                "חולצת ורודה": ("#e77bb6", "plain"),
            }
            pants_options = {"ג׳ינס כחול": "#315a9b", "מכנס שחור": "#252936", "מכנס לבן": "#e9edf2", "מכנס אדום": "#a9323b", "מכנס ירוק": "#39734b"}
            hair_options = {"ללא שיער": "none", "קצר שחור": "short_black", "קצר חום": "short_brown", "בלונדיני": "blond", "קוצים": "spiky", "ארוך סגול": "long_purple", "אדום": "red"}
            eye_options = {"עיניים רגילות": "normal", "עיניים גדולות": "big", "עיניים שמחות": "happy", "עין אחת עצומה": "wink"}
            brow_options = {"גבות רגילות": "normal", "גבות עבות": "thick", "גבות כועסות": "angry", "ללא גבות": "none"}
            mouth_options = {"חיוך": "smile", "פה פתוח": "open", "חיוך קטן": "small", "פה ישר": "flat"}
            shoe_options = {"נעליים שחורות": "#252525", "נעליים לבנות": "#f5f5f5", "נעליים אדומות": "#d64242", "נעליים כחולות": "#3478d4"}
            hat_options = {"ללא כובע": "none", "כובע מצחייה": "cap", "כתר": "crown", "כובע קסמים": "wizard"}
            accessory_options = {"ללא אביזר": "none", "משקפי שמש": "glasses", "משקפיים": "spectacles", "הילה": "halo"}
            def chosen(options, key, default):
                value = saved_style.get(key, default)
                return value if value in options else default
            left, right = st.columns([1, 1.35], gap="large")
            with left:
                skin_name = st.selectbox("🎨 גוון עור", list(skin_options), index=list(skin_options).index(chosen(skin_options, "skin", "בהיר")))
                default_shirt = chosen(shirt_options, "shirt", "חולצת טי כחולה")
                if "avatar_selected_shirt" not in st.session_state:
                    st.session_state.avatar_selected_shirt = default_shirt
                st.markdown("### 👕 בחר חולצה")
                shirt_cols = st.columns(3)
                for shirt_index, (shirt_label, shirt_data) in enumerate(shirt_options.items()):
                    shirt_color_preview, shirt_pattern_preview = shirt_data
                    with shirt_cols[shirt_index % 3]:
                        shirt_thumb = f"""<svg viewBox="0 0 120 110" width="100%" xmlns="http://www.w3.org/2000/svg"><defs><linearGradient id="fabric{shirt_index}" x2="0" y2="1"><stop stop-color="white" stop-opacity=".24"/><stop offset="1" stop-color="#111" stop-opacity=".12"/></linearGradient></defs><path d="M38 18 L20 28 7 49 23 61 33 51 33 99 87 99 87 51 97 61 113 49 100 28 82 18 Q60 31 38 18Z" fill="{shirt_color_preview}" stroke="#444" stroke-opacity=".25" stroke-width="2"/><path d="M38 18 Q60 36 82 18" fill="none" stroke="#fff" stroke-opacity=".5" stroke-width="3"/><path d="M38 22 L38 95 M82 22 L82 95" stroke="#fff" stroke-opacity=".12" stroke-width="2"/><rect x="7" y="0" width="106" height="108" rx="9" fill="url(#fabric{shirt_index})"/></svg>"""
                        st.markdown(shirt_thumb, unsafe_allow_html=True)
                        is_selected = st.session_state.avatar_selected_shirt == shirt_label
                        if st.button(("✅ " if is_selected else "") + shirt_label, key=f"avatar_shirt_{shirt_index}", use_container_width=True, type="primary" if is_selected else "secondary"):
                            st.session_state.avatar_selected_shirt = shirt_label
                            st.rerun()
                shirt_name = st.session_state.avatar_selected_shirt
                def render_image_choices(title, options, state_key, style_key, default, kind, columns=3):
                    selected_default = chosen(options, style_key, default)
                    if state_key not in st.session_state:
                        st.session_state[state_key] = selected_default
                    st.markdown(f"### {title}")
                    cols = st.columns(columns)
                    for option_index, (option_label, option_value) in enumerate(options.items()):
                        if kind == "skin":
                            visual = f'<circle cx="60" cy="47" r="29" fill="{option_value}" stroke="#777" stroke-width="2"/><path d="M42 46 Q60 31 78 46" stroke="#fff" stroke-opacity=".3" stroke-width="5" fill="none"/>'
                        elif kind == "pants":
                            visual = f'<path d="M35 12 L85 12 91 96 65 96 60 48 55 96 29 96Z" fill="{option_value}" stroke="#333" stroke-opacity=".3" stroke-width="2"/><path d="M60 15 L60 48" stroke="#fff" stroke-opacity=".35" stroke-width="3"/>'
                        elif kind == "shoes":
                            visual = f'<path d="M22 54 Q43 58 56 42 L68 58 96 68 Q105 74 99 88 L22 88 Q12 80 22 54Z" fill="{option_value}" stroke="#333" stroke-opacity=".35" stroke-width="2"/><path d="M22 78 L100 78" stroke="#fff" stroke-opacity=".75" stroke-width="4"/>'
                        elif kind == "hair":
                            hair_colors = {"none":"#e6c4a5","short_black":"#24202a","short_brown":"#70452e","blond":"#edc64e","spiky":"#27232a","long_purple":"#874fc1","red":"#c84632"}
                            visual = f'<path d="M29 95 L29 47 Q30 8 60 8 Q91 8 91 47 L91 95 78 95 78 48 Q60 30 42 48 L42 95Z" fill="{hair_colors.get(option_value, "#24202a")}"/><ellipse cx="60" cy="54" rx="27" ry="34" fill="#e8b995"/>'
                            if option_value == "none":
                                visual = '<ellipse cx="60" cy="54" rx="27" ry="34" fill="#e8b995"/>'
                            elif option_value == "spiky":
                                visual = '<path d="M31 43 L25 16 45 28 49 3 62 27 78 4 79 29 99 18 89 49Z" fill="#27232a"/><ellipse cx="60" cy="57" rx="27" ry="34" fill="#e8b995"/>'
                        elif kind == "hat":
                            hat_shapes = {"none":"","cap":'<path d="M25 48 Q29 13 60 13 Q91 13 95 48 L105 58 16 58Z" fill="#d34b3e"/>',"crown":'<path d="M29 54 L24 31 Q23 27 28 30 L44 41 56 19 Q60 13 64 19 L76 41 92 30 Q97 27 96 32 L91 54Z" fill="#f6c945" stroke="#9a6817" stroke-width="3" stroke-linejoin="round"/><path d="M27 53 Q60 60 93 53 L90 66 Q60 73 30 66Z" fill="#e3a923" stroke="#9a6817" stroke-width="2"/><circle cx="44" cy="49" r="3.5" fill="#4db6e8"/><circle cx="60" cy="41" r="4" fill="#e85d75"/><circle cx="76" cy="49" r="3.5" fill="#55b978"/>',"wizard":'<path d="M28 57 L60 3 92 57Z" fill="#523e91"/><ellipse cx="60" cy="57" rx="43" ry="8" fill="#d6b34e"/>'}
                            visual = '<ellipse cx="60" cy="84" rx="31" ry="9" fill="#e8b995"/>' + hat_shapes.get(option_value, "")
                        elif kind == "eyes":
                            eye_shapes = {"normal":'<circle cx="43" cy="50" r="6"/><circle cx="77" cy="50" r="6"/>',"big":'<circle cx="43" cy="50" r="10" fill="white"/><circle cx="77" cy="50" r="10" fill="white"/><circle cx="43" cy="50" r="5"/><circle cx="77" cy="50" r="5"/>',"happy":'<path d="M34 52 Q43 39 52 52 M68 52 Q77 39 86 52" stroke="#222" stroke-width="5" fill="none"/>',"wink":'<circle cx="43" cy="50" r="6"/><path d="M68 51 Q77 40 86 51" stroke="#222" stroke-width="5" fill="none"/>'}
                            visual = '<ellipse cx="60" cy="52" rx="43" ry="39" fill="#e8b995"/>' + eye_shapes.get(option_value, "")
                        elif kind == "brows":
                            brow_shapes = {"normal":'<path d="M31 37 Q43 29 54 37 M66 37 Q77 29 89 37" stroke="#49352d" stroke-width="5" fill="none"/>',"thick":'<path d="M29 37 Q43 25 56 37 M64 37 Q77 25 91 37" stroke="#30251f" stroke-width="9" fill="none"/>',"angry":'<path d="M30 30 L55 41 M65 41 L90 30" stroke="#49352d" stroke-width="7"/>',"none":""}
                            visual = '<ellipse cx="60" cy="53" rx="43" ry="39" fill="#e8b995"/>' + brow_shapes.get(option_value, "")
                        elif kind == "mouth":
                            mouth_shapes = {"smile":'<path d="M42 57 Q60 78 78 57" stroke="#713b38" stroke-width="5" fill="none"/>',"open":'<ellipse cx="60" cy="65" rx="9" ry="12" fill="#713b38"/>',"small":'<path d="M50 64 Q60 72 70 64" stroke="#713b38" stroke-width="4" fill="none"/>',"flat":'<path d="M48 64 L72 64" stroke="#713b38" stroke-width="5"/>'}
                            visual = '<ellipse cx="60" cy="48" rx="43" ry="39" fill="#e8b995"/>' + mouth_shapes.get(option_value, "")
                        else:
                            accessory_shapes = {"none":"","glasses":'<rect x="22" y="35" width="34" height="25" rx="7" fill="#26364b" stroke="#111" stroke-width="3"/><rect x="64" y="35" width="34" height="25" rx="7" fill="#26364b" stroke="#111" stroke-width="3"/><path d="M56 45 L64 45" stroke="#111" stroke-width="4"/>',"spectacles":'<rect x="22" y="35" width="34" height="25" rx="7" fill="none" stroke="#30343b" stroke-width="4"/><rect x="64" y="35" width="34" height="25" rx="7" fill="none" stroke="#30343b" stroke-width="4"/>',"halo":'<ellipse cx="60" cy="25" rx="37" ry="9" fill="none" stroke="#f5d34e" stroke-width="7"/>'}
                            visual = '<ellipse cx="60" cy="62" rx="32" ry="31" fill="#e8b995"/>' + accessory_shapes.get(option_value, "")
                        thumb = f'<svg viewBox="0 0 120 110" width="100%" xmlns="http://www.w3.org/2000/svg">{visual}</svg>'
                        with cols[option_index % columns]:
                            st.markdown(thumb, unsafe_allow_html=True)
                            selected = st.session_state[state_key] == option_label
                            if st.button(("✅ " if selected else "") + option_label, key=f"{state_key}_{option_index}", use_container_width=True, type="primary" if selected else "secondary"):
                                st.session_state[state_key] = option_label
                                st.rerun()
                    return st.session_state[state_key]

                skin_name = render_image_choices("🎨 גוון עור", skin_options, "avatar_skin_choice", "skin", "בהיר", "skin", columns=3)
                pants_name = render_image_choices("👖 מכנסיים", pants_options, "avatar_pants_choice", "pants", "ג׳ינס כחול", "pants")
                shoe_name = render_image_choices("👟 נעליים", shoe_options, "avatar_shoes_choice", "shoes", "נעליים שחורות", "shoes")
                hair_name = render_image_choices("💇 שיער", hair_options, "avatar_hair_choice", "hair", "קצר שחור", "hair")
                hat_name = render_image_choices("🧢 כובעים", hat_options, "avatar_hat_choice", "hat", "ללא כובע", "hat")
                eye_name = render_image_choices("👀 עיניים", eye_options, "avatar_eyes_choice", "eyes", "עיניים רגילות", "eyes")
                brow_name = render_image_choices("〰️ גבות", brow_options, "avatar_brows_choice", "brows", "גבות רגילות", "brows")
                mouth_name = render_image_choices("🙂 פה", mouth_options, "avatar_mouth_choice", "mouth", "חיוך", "mouth")
                accessory_name = render_image_choices("✨ אביזרים", accessory_options, "avatar_accessory_choice", "accessory", "ללא אביזר", "accessory")
            skin = skin_options[skin_name]
            shirt_color, shirt_pattern = shirt_options[shirt_name]
            pants_color = pants_options[pants_name]
            shoes_color = shoe_options[shoe_name]
            hair_id = hair_options[hair_name]
            hat_id = hat_options[hat_name]
            eyes_id = eye_options[eye_name]
            brows_id = brow_options[brow_name]
            mouth_id = mouth_options[mouth_name]
            accessory_id = accessory_options[accessory_name]
            hair_svg = {
                "none": "",
                "short_black": '<path d="M91 103 Q87 44 150 42 Q213 43 209 104 L195 88 Q150 68 105 91Z" fill="#24202a"/>',
                "short_brown": '<path d="M91 103 Q87 44 150 42 Q213 43 209 104 L195 88 Q150 68 105 91Z" fill="#70452e"/>',
                "blond": '<path d="M91 104 Q86 39 150 40 Q215 39 210 104 L195 88 Q150 67 105 91Z" fill="#edc64e"/>',
                "spiky": '<path d="M99 105 Q94 88 101 76 L111 84 Q112 64 128 57 L135 79 Q148 61 162 58 L163 81 Q179 65 192 71 L187 91 Q201 87 208 98 L204 108Z" fill="#27232a"/>',
                "long_purple": '<path d="M91 103 Q85 39 150 40 Q216 39 210 103 L213 181 190 181 190 91 Q150 69 106 91 L108 181 87 181Z" fill="#874fc1"/>',
                "red": '<path d="M91 103 Q87 44 150 42 Q213 43 209 104 L195 88 Q150 68 105 91Z" fill="#c84632"/>'
            }[hair_id]
            brow_svg = {
                "normal": '<path d="M111 112 Q123 106 135 112 M165 112 Q177 106 189 112" stroke="#49352d" stroke-width="5" fill="none" stroke-linecap="round"/>',
                "thick": '<path d="M108 112 Q123 101 138 111 M162 111 Q177 101 192 112" stroke="#30251f" stroke-width="9" fill="none" stroke-linecap="round"/>',
                "angry": '<path d="M108 105 L138 116 M162 116 L192 105" stroke="#49352d" stroke-width="7" fill="none" stroke-linecap="round"/>',
                "none": ""
            }[brows_id]
            eye_svg = {
                "normal": '<circle cx="124" cy="129" r="7" fill="#24232a"/><circle cx="176" cy="129" r="7" fill="#24232a"/>',
                "big": '<circle cx="124" cy="129" r="11" fill="white"/><circle cx="176" cy="129" r="11" fill="white"/><circle cx="124" cy="130" r="6" fill="#24232a"/><circle cx="176" cy="130" r="6" fill="#24232a"/>',
                "happy": '<path d="M113 132 Q124 119 135 132 M165 132 Q176 119 187 132" stroke="#24232a" stroke-width="6" fill="none" stroke-linecap="round"/>',
                "wink": '<circle cx="124" cy="129" r="7" fill="#24232a"/><path d="M164 130 Q176 120 188 130" stroke="#24232a" stroke-width="6" fill="none" stroke-linecap="round"/>'
            }[eyes_id]
            mouth_svg = {
                "smile": '<path d="M130 153 Q150 174 170 153" stroke="#713b38" stroke-width="5" fill="none" stroke-linecap="round"/>',
                "open": '<ellipse cx="150" cy="157" rx="10" ry="13" fill="#713b38"/>',
                "small": '<path d="M140 157 Q150 164 160 157" stroke="#713b38" stroke-width="4" fill="none" stroke-linecap="round"/>',
                "flat": '<path d="M137 157 L163 157" stroke="#713b38" stroke-width="5" fill="none" stroke-linecap="round"/>'
            }[mouth_id]
            hat_svg = {
                "none": "",
                "cap": '<path d="M88 82 Q100 43 150 43 Q200 43 212 82 L218 91 82 91Z" fill="#d34b3e"/><path d="M150 45 L150 85" stroke="#f4d15c" stroke-width="5"/>',
                "crown": '<path d="M111 78 L104 48 Q103 43 109 47 L130 62 L147 34 Q151 27 155 34 L172 62 L193 47 Q199 43 198 49 L191 78Z" fill="#f6c945" stroke="#9a6817" stroke-width="4" stroke-linejoin="round"/><path d="M108 77 Q151 85 194 77 L190 91 Q151 99 112 91Z" fill="#e3a923" stroke="#9a6817" stroke-width="3"/><path d="M113 82 Q151 90 189 82" fill="none" stroke="#fff2a6" stroke-width="3" opacity=".9"/><circle cx="130" cy="70" r="4.5" fill="#4db6e8" stroke="#fff" stroke-width="1.5"/><circle cx="151" cy="59" r="5.5" fill="#e85d75" stroke="#fff" stroke-width="1.5"/><circle cx="172" cy="70" r="4.5" fill="#55b978" stroke="#fff" stroke-width="1.5"/>',
                "wizard": '<path d="M105 85 L150 5 195 85Z" fill="#523e91"/><ellipse cx="150" cy="84" rx="58" ry="10" fill="#d6b34e"/>'
            }[hat_id]
            face_accessory_svg = {
                "none": "",
                "glasses": '<rect x="103" y="116" width="39" height="27" rx="8" fill="#26364b" fill-opacity=".88" stroke="#111" stroke-width="4"/><rect x="158" y="116" width="39" height="27" rx="8" fill="#26364b" fill-opacity=".88" stroke="#111" stroke-width="4"/><path d="M142 126 L158 126" stroke="#111" stroke-width="5"/>',
                "spectacles": '<rect x="103" y="116" width="39" height="27" rx="8" fill="none" stroke="#30343b" stroke-width="4"/><rect x="158" y="116" width="39" height="27" rx="8" fill="none" stroke="#30343b" stroke-width="4"/><path d="M142 126 L158 126 M103 126 L94 121 M197 126 L206 121" stroke="#30343b" stroke-width="4"/>',
                "halo": '<ellipse cx="150" cy="27" rx="48" ry="11" fill="none" stroke="#f5d34e" stroke-width="8"/>'
            }[accessory_id]
            pattern_svg = {
                "plain": "",
                "stripes": '<path d="M104 220 L196 220 M104 242 L196 242 M104 264 L196 264" stroke="#2878d0" stroke-width="9"/>',
                "sport": '<path d="M104 212 L196 212" stroke="#f5df65" stroke-width="9"/><text x="150" y="257" text-anchor="middle" font-size="25" font-weight="bold" fill="white">10</text>',
                "hoodie": '<path d="M122 198 Q150 178 178 198" fill="none" stroke="#b99be8" stroke-width="10"/><path d="M150 205 L150 285" stroke="#b99be8" stroke-width="4"/>',
                "space": '<circle cx="128" cy="235" r="8" fill="#7de5ff"/><circle cx="175" cy="260" r="5" fill="#f4d35e"/><path d="M130 265 Q150 225 176 220" stroke="#7de5ff" stroke-width="4" fill="none"/>'
            }[shirt_pattern]
            avatar_svg = f'''<svg viewBox="0 0 320 540" width="100%" style="max-width:380px;height:auto" xmlns="http://www.w3.org/2000/svg">
            <defs>
              <linearGradient id="scene" x2="0" y2="1"><stop stop-color="#d9efff"/><stop offset="1" stop-color="#f4e9dc"/></linearGradient>
              <linearGradient id="skinShade" x2="1" y2="1"><stop stop-color="{skin}"/><stop offset=".55" stop-color="{skin}"/><stop offset="1" stop-color="#8d5946" stop-opacity=".28"/></linearGradient>
              <linearGradient id="fabricShade" x2="1" y2="1"><stop stop-color="#fff" stop-opacity=".25"/><stop offset=".48" stop-color="#fff" stop-opacity="0"/><stop offset="1" stop-color="#111" stop-opacity=".22"/></linearGradient>
              <linearGradient id="pantsShade" x2="1" y2="0"><stop stop-color="#111" stop-opacity=".18"/><stop offset=".5" stop-color="#fff" stop-opacity=".08"/><stop offset="1" stop-color="#111" stop-opacity=".2"/></linearGradient>
              <filter id="personShadow"><feDropShadow dx="0" dy="8" stdDeviation="7" flood-opacity=".22"/></filter>
            </defs>
            <rect x="3" y="3" width="314" height="534" rx="25" fill="url(#scene)"/>
            <ellipse cx="160" cy="510" rx="91" ry="15" fill="#667789" opacity=".22"/>
            <g filter="url(#personShadow)">
              <!-- legs and shoes -->
              <path d="M124 337 Q119 388 120 461 L151 461 Q159 405 159 341Z" fill="{pants_color}"/>
              <path d="M161 341 Q160 405 169 461 L200 461 Q201 388 194 337Z" fill="{pants_color}"/>
              <path d="M124 337 Q119 388 120 461 L151 461 Q159 405 159 341Z" fill="url(#pantsShade)"/>
              <path d="M161 341 Q160 405 169 461 L200 461 Q201 388 194 337Z" fill="url(#pantsShade)"/>
              <path d="M118 452 Q135 459 153 452 L157 480 Q153 493 106 491 Q96 489 103 475Z" fill="{shoes_color}"/>
              <path d="M167 452 Q184 459 202 452 L217 475 Q224 489 211 491 L166 491 Q160 486 167 452Z" fill="{shoes_color}"/>
              <path d="M104 482 Q129 487 155 482 M166 482 Q191 487 216 482" stroke="#fff" stroke-opacity=".65" stroke-width="4" fill="none"/>
              <!-- neck -->
              <path d="M143 164 L177 164 L181 202 Q160 219 139 202Z" fill="url(#skinShade)"/>
              <!-- arms behind shirt -->
              <path d="M111 205 Q92 212 86 244 L70 315 Q68 330 82 335 Q95 337 101 320 L126 255Z" fill="url(#skinShade)"/>
              <path d="M209 205 Q228 212 234 244 L250 315 Q252 330 238 335 Q225 337 219 320 L194 255Z" fill="url(#skinShade)"/>
              <path d="M70 315 Q63 333 76 345 Q88 350 96 334 L101 320Z" fill="{skin}"/>
              <path d="M250 315 Q257 333 244 345 Q232 350 224 334 L219 320Z" fill="{skin}"/>
              <!-- shirt body and sleeves -->
              <path d="M119 194 Q137 181 147 185 Q160 198 173 185 Q185 181 201 194 L226 216 207 254 195 246 199 344 Q160 359 121 344 L125 246 113 254 94 216Z" fill="{shirt_color}" stroke="#273342" stroke-opacity=".16" stroke-width="2"/>
              <path d="M119 194 Q137 181 147 185 Q160 198 173 185 Q185 181 201 194 L226 216 207 254 195 246 199 344 Q160 359 121 344 L125 246 113 254 94 216Z" fill="url(#fabricShade)"/>
              <path d="M147 187 Q160 207 173 187" stroke="#333" stroke-opacity=".22" stroke-width="4" fill="none"/>
              <path d="M160 205 L160 343" stroke="#fff" stroke-opacity=".13" stroke-width="2"/>
              {pattern_svg}
            </g>
            <!-- Draw the head outside the body shadow group so it is always on top. -->
            <g id="avatar-head">
              <ellipse cx="105" cy="119" rx="13" ry="20" fill="{skin}" stroke="#704936" stroke-width="2"/>
              <ellipse cx="215" cy="119" rx="13" ry="20" fill="{skin}" stroke="#704936" stroke-width="2"/>
              <path d="M103 112 Q103 43 160 42 Q217 43 217 112 L213 145 Q207 184 160 190 Q113 184 107 145Z"
                    fill="{skin}" stroke="#704936" stroke-width="3"/>
              <path d="M111 105 Q113 55 160 53 Q207 55 209 105" fill="none" stroke="#fff" stroke-opacity=".28" stroke-width="4"/>
              <path d="M119 163 Q160 190 201 163" fill="none" stroke="#704936" stroke-opacity=".22" stroke-width="2"/>
              <g transform="translate(10 -2)">{hair_svg}</g>
              {brow_svg}
              {eye_svg}
              <path d="M157 132 Q151 143 155 148 Q160 152 165 147" stroke="#704936" stroke-width="2.5" fill="none" stroke-linecap="round"/>
              <ellipse cx="132" cy="151" rx="10" ry="5" fill="#d97878" opacity=".25"/>
              <ellipse cx="188" cy="151" rx="10" ry="5" fill="#d97878" opacity=".25"/>
              {mouth_svg}
              {face_accessory_svg}
              <g transform="translate(10 0)">{hat_svg}</g>
            </g>
            <text x="160" y="522" text-anchor="middle" font-family="Arial" font-size="13" fill="#44546a">הדמות שלי</text>
            </svg>'''
            with right:
                st.markdown("### 👤 תצוגה מקדימה")
                # Render the complete SVG in an isolated HTML iframe. Streamlit's
                # Markdown HTML sanitizer can otherwise omit nested SVG groups.
                st.components.v1.html(
                    f'<div style="background:#f4f7fb;border:1px solid #dce4ee;border-radius:22px;padding:12px;text-align:center">{avatar_svg}</div>',
                    height=570,
                    scrolling=False,
                )
                st.caption(f"{shirt_name} · {pants_name} · {hair_name}")
            if st.button("💾 שמור את הדמות שלי", use_container_width=True, type="primary"):
                style = {
                    "skin": skin_name, "shirt": shirt_name, "pants": pants_name,
                    "shoes": shoe_name, "hair": hair_name, "hat": hat_name,
                    "eyes": eye_name, "brows": brow_name, "mouth": mouth_name,
                    "accessory": accessory_name
                }
                db.save_avatar(current_user, skin_options[skin_name], accessory_id, style=style)
                st.success("הדמות נשמרה בהצלחה! 🎉")
                st.rerun()
        except Exception:
            logger.exception("Could not load or save avatar")
            st.error("לא ניתן לטעון או לשמור את עיצוב הדמות כרגע.")
    elif st.session_state.app_section == "chat":
        if st.button("⬅️ חזרה לבחירה"):
            st.session_state.app_section = "home"
            st.rerun()
        render_messages_chat(current_user)

    elif st.session_state.app_section == "website_links":
        if st.button("⬅️ חזרה לבחירה"):
            st.session_state.app_section = "home"
            st.rerun()
        st.header("🔗 הקישורים שלי לאתרים")
        st.caption("הקישורים נשמרים בנפרד לכל משתמש.")
        with st.form("add_website_link_form", clear_on_submit=True):
            site_name = st.text_input("שם האתר", placeholder="לדוגמה: YouTube")
            site_description = st.text_input("מה זה האתר?", placeholder="לדוגמה: סרטונים ומוזיקה")
            site_url = st.text_input("כתובת האתר", placeholder="https://example.com")
            add_col, all_col = st.columns(2)
            with add_col:
                save_link = st.form_submit_button("➕ הוסף קישור", use_container_width=True)
            with all_col:
                save_link_for_all = st.form_submit_button("🌐 הוסף לכולם", use_container_width=True)
        if save_link or save_link_for_all:
            normalized_url = clean_text(site_url)
            if not site_name.strip() or not site_description.strip() or not normalized_url:
                st.warning("נא למלא שם אתר, תיאור וכתובת.")
            else:
                if not re.match(r"^https?://", normalized_url, flags=re.IGNORECASE):
                    normalized_url = "https://" + normalized_url
                try:
                    if save_link_for_all:
                        added_count = db.add_website_link_to_all(site_name.strip(), site_description.strip(), normalized_url)
                        st.success(f"הקישור נוסף בהצלחה ל־{added_count} משתמשים.")
                    else:
                        db.add_website_link(current_user, site_name.strip(), site_description.strip(), normalized_url)
                        st.success("הקישור נשמר בהצלחה.")
                    st.rerun()
                except Exception:
                    logger.exception("Failed to add website link (all=%s) for %s", save_link_for_all, current_user)
                    st.error("שמירת הקישור נכשלה. נסה שוב.")
        st.divider()
        try:
            website_links = db.load_website_links(current_user)
            if not website_links:
                st.info("עדיין לא הוספת קישורים.")
            else:
                for link in website_links:
                    link_col, delete_col = st.columns([5, 1])
                    with link_col:
                        st.markdown(f"**{link['name']}**")
                        st.write(link["description"])
                        st.markdown(f"[פתיחת האתר]({link['url']})")
                    with delete_col:
                        if st.button("🗑️ מחק", key=f"delete_website_link_{link['id']}"):
                            try:
                                db.delete_website_link(current_user, link["id"])
                                st.success("הקישור נמחק.")
                                st.rerun()
                            except Exception:
                                logger.exception("Failed to delete website link %s", link["id"])
                                st.error("מחיקת הקישור נכשלה.")
                    st.divider()
        except Exception:
            logger.exception("Failed to load website links for %s", current_user)
            st.error("לא ניתן לטעון את הקישורים כרגע.")

    elif st.session_state.app_section == "games":
        if st.button("⬅️ חזרה לבחירה"):
            st.session_state.app_section = "home"
            st.rerun()
        st.header("🎮 אזור המשחקים")
        st.markdown("### 🌍 משחקים חדשים")
        creature_col, avatar_col = st.columns(2)
        with creature_col:
            st.markdown("**🧠 עולם היצורים**")
            st.caption("עולם תלת־ממדי: מסוע יצורים, בסיסים, קנייה, איסוף מטבעות וגניבת פריטים.")
            if st.button("▶️ שחק בעולם היצורים", key="open_creature_game", use_container_width=True, type="primary"):
                st.session_state.app_section = "creature_game"
                st.rerun()
        with avatar_col:
            st.markdown("**🎨 עיצוב דמות**")
            st.caption("בחר צבע ואביזר לדמות שלך בעולם.")
            if st.button("🎨 עצב את הדמות", key="open_avatar", use_container_width=True):
                st.session_state.app_section = "avatar"
                st.rerun()
        st.divider()
        score_event = game_score_listener(default=None, key="game_score_listener")
        if score_event:
            event_nonce = str(score_event.get("nonce", ""))
            if event_nonce and st.session_state.get("last_game_score_nonce") != event_nonce:
                try:
                    db.record_game_result(
                        current_user,
                        score_event.get("game"),
                        score=int(score_event.get("score", 0) or 0),
                        outcome=score_event.get("outcome"),
                    )
                    st.session_state.last_game_score_nonce = event_nonce
                    st.toast("השיא והתוצאה נשמרו בהצלחה! 🏆")
                except Exception:
                    logger.exception("Could not save game result event")
                    st.warning("לא הצלחנו לשמור את תוצאת המשחק.")
        try:
            game_stats = db.get_game_stats(current_user)
            labels = [
                ("snake", "🐍 סנייק"),
                ("doodle_jump", "🟢 דודל ג'מפ"),
                ("guess_battle", "⚔️ קרב הניחושים"),
            ]
            stat_cols = st.columns(3)
            for stat_col, (game_key, game_label) in zip(stat_cols, labels):
                item = game_stats.get(game_key, {})
                with stat_col:
                    st.markdown(f"**{game_label}**")
                    if game_key == "guess_battle":
                        st.metric("ניצחונות / הפסדים", f"{item.get('wins', 0)} / {item.get('losses', 0)}")
                    else:
                        st.metric("שיא נקודות", item.get("best_score", 0))
                    st.caption(f"משחקים: {item.get('games_played', 0)}")
        except Exception:
            logger.exception("Could not load personal game records")
            st.caption("לא ניתן לטעון את השיאים כרגע.")
        game_snake, game_build, game_doodle, game_guess = st.columns(4)
        with game_snake:
            if st.button("🐍 משחק סנייק", use_container_width=True, type="primary"):
                render_snake_game()
        with game_build:
            if st.button("🧱 עולם הבנייה", use_container_width=True, type="primary"):
                render_build_game(current_user)
        with game_doodle:
            if st.button("🟢 דודל ג'מפ", use_container_width=True, type="primary"):
                render_doodle_jump()
        with game_guess:
            if st.button("⚔️ קרב הניחושים", use_container_width=True, type="primary"):
                render_guess_battle(current_user)

    elif st.session_state.app_section == "calendar":
        if st.button("⬅️ חזרה לבחירה"):
            st.session_state.app_section = "home"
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

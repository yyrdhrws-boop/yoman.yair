import logging
import re
from datetime import date
import pandas as pd
import streamlit as st
from supabase import create_client

logger = logging.getLogger(__name__)


def _supabase_config():
    """Read and normalize Streamlit secrets for the Supabase Python client."""
    try:
        url = str(st.secrets["SUPABASE_URL"]).strip().rstrip("/")
        key = str(st.secrets["SUPABASE_KEY"]).strip()
    except KeyError as exc:
        raise RuntimeError(
            "חסרה הגדרת SUPABASE_URL או SUPABASE_KEY ב־Streamlit Secrets "
            "(ברמה הראשית, לא בתוך סעיף)."
        ) from exc

    # Supabase Python client expects the project URL, not its REST endpoint.
    if url.endswith("/rest/v1"):
        url = url[:-len("/rest/v1")].rstrip("/")
    if not url.startswith(("https://", "http://")) or not key:
        raise RuntimeError("כתובת או מפתח Supabase אינם תקינים ב־Streamlit Secrets.")
    return url, key


@st.cache_resource
def get_supabase():
    url, key = _supabase_config()
    return create_client(url, key)


def _data(response):
    return response.data or []


def users_frame():
    rows = _data(get_supabase().table("profiles").select("id,email,full_name,manager").order("email").execute())
    return pd.DataFrame(rows, columns=["id", "email", "full_name", "manager"])


def user_id_for_email(email):
    rows = _data(
        get_supabase().table("profiles").select("id").eq("email", email.lower()).limit(1).execute()
    )
    return rows[0]["id"] if rows else None


def is_manager(email):
    rows = _data(
        get_supabase().table("profiles").select("manager").eq("email", email.lower()).limit(1).execute()
    )
    return bool(rows and rows[0].get("manager"))


def verify_password(email, password):
    # A fresh client per login avoids sharing an authenticated session between Streamlit users.
    from supabase import create_client
    url, key = _supabase_config()
    auth_client = create_client(url, key)
    try:
        auth_client.auth.sign_in_with_password({"email": email.lower(), "password": password})
        return True
    except Exception:
        return False


def create_user(email, password, full_name=""):
    sb = get_supabase()
    existing = _data(sb.table("profiles").select("id").eq("email", email.lower()).limit(1).execute())
    if existing:
        return False, f"המשתמש '{email}' כבר קיים במערכת."
    created = sb.auth.admin.create_user({
        "email": email.lower(),
        "password": password,
        "email_confirm": True,
    })
    user = getattr(created, "user", None)
    if user is None:
        return False, "יצירת חשבון ההתחברות נכשלה."
    try:
        sb.table("profiles").insert({
            "id": user.id,
            "email": email.lower(),
            "full_name": full_name.strip(),
            "manager": False,
        }).execute()
    except Exception:
        logger.exception("Could not create profile for %s; deleting auth user", email)
        try:
            sb.auth.admin.delete_user(user.id)
        except Exception:
            logger.exception("Could not roll back Auth user %s", email)
        return False, "יצירת פרופיל המשתמש נכשלה. לא הושלמה יצירת המשתמש."
    return True, f"✅ המשתמש '{email}' נוסף בהצלחה."


def update_user_name(email, full_name):
    response = get_supabase().table("profiles").update(
        {"full_name": full_name.strip()}
    ).eq("email", email.lower()).execute()
    return bool(_data(response))


def update_user_password(email, new_password):
    """Change a user's Supabase Auth password without changing their email."""
    uid = user_id_for_email(email)
    if not uid:
        raise RuntimeError("User profile not found")
    if len(new_password) < 6:
        raise ValueError("Password must contain at least six characters")
    get_supabase().auth.admin.update_user_by_id(
        uid,
        {"password": new_password},
    )


def delete_user(email):
    sb = get_supabase()
    uid = user_id_for_email(email)
    if not uid:
        return False, "המשתמש לא נמצא במערכת."
    try:
        # Foreign-key cascade removes personal and recurring events.
        sb.auth.admin.delete_user(uid)
        return True, f"🗑️ המשתמש '{email}' וכל הנתונים המשויכים אליו נמחקו."
    except Exception:
        logger.exception("Supabase user deletion failed for %s", email)
        return False, "מחיקת המשתמש נכשלה. לא בוצע שינוי יזום נוסף."


def delete_expired_schedule_events(email, today, current_time):
    """Delete only one-time events whose date/time has already passed."""
    uid = user_id_for_email(email)
    if not uid:
        return
    table = get_supabase().table("user_schedule_events")
    table.delete().eq("user_id", uid).lt("event_date", today).execute()
    table.delete().eq("user_id", uid).eq("event_date", today).lt("event_time", current_time).execute()


def delete_expired_schedule_events_for_all(today, current_time):
    """Delete expired one-time events for every user; recurring events are untouched."""
    table = get_supabase().table("user_schedule_events")
    table.delete().lt("event_date", today).execute()
    table.delete().eq("event_date", today).lt("event_time", current_time).execute()

def delete_chat_messages_older_than(cutoff_iso):
    """Delete ordinary public and private chat messages older than the given timestamp."""
    get_supabase().table("user_chat_messages").delete().eq("is_pinned", False).lt("created_at", cutoff_iso).execute()


def delete_expired_pinned_chat_messages(cutoff_iso):
    """Delete pinned public messages older than the given timestamp."""
    get_supabase().table("user_chat_messages").delete().eq("is_pinned", True).lt("created_at", cutoff_iso).execute()




def list_chat_users(current_email):
    """Return registered users other than the current user for private chat selection."""
    rows = _data(
        get_supabase().table("profiles")
        .select("id,email,full_name")
        .order("email")
        .execute()
    )
    return [row for row in rows if row.get("email", "").lower() != current_email.lower()]


def load_chat_messages(email, recipient_id=None, limit=200, group_id=None):
    """Load public, private, or group messages visible to the current user."""
    uid = user_id_for_email(email)
    if not uid:
        raise RuntimeError("User profile not found")
    table = get_supabase().table("user_chat_messages")
    query = table.select("id,sender_id,recipient_id,message,created_at,is_pinned,group_id").eq("is_pinned", False)
    if group_id is not None:
        membership = _data(
            get_supabase().table("chat_group_members")
            .select("group_id").eq("group_id", int(group_id)).eq("user_id", uid).limit(1).execute()
        )
        if not membership:
            raise PermissionError("User is not a member of this chat group")
        query = query.eq("group_id", int(group_id))
    else:
        query = query.is_("group_id", "null")
        if recipient_id is None:
            query = query.is_("recipient_id", "null")
        else:
            query = query.or_(
                f"and(sender_id.eq.{uid},recipient_id.eq.{recipient_id}),"
                f"and(sender_id.eq.{recipient_id},recipient_id.eq.{uid})"
            )
    rows = _data(query.order("created_at", desc=True).limit(limit).execute())
    rows.reverse()

    profiles = _data(
        get_supabase().table("profiles").select("id,email,full_name").execute()
    )
    profile_by_id = {row["id"]: row for row in profiles}
    for row in rows:
        sender = profile_by_id.get(row["sender_id"], {})
        row["sender_email"] = sender.get("email", "")
        row["sender_name"] = (sender.get("full_name") or "").strip() or sender.get("email", "")
        row["created_at"] = str(row.get("created_at", ""))
    return rows


def load_pinned_public_message():
    """Return the current pinned public message, if one exists."""
    rows = _data(
        get_supabase().table("user_chat_messages")
        .select("id,sender_id,message,created_at")
        .is_("recipient_id", "null")
        .is_("group_id", "null")
        .eq("is_pinned", True)
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    )
    if not rows:
        return None
    row = rows[0]
    profiles = _data(
        get_supabase().table("profiles")
        .select("id,email,full_name")
        .eq("id", row["sender_id"])
        .limit(1)
        .execute()
    )
    sender = profiles[0] if profiles else {}
    row["sender_email"] = sender.get("email", "")
    row["sender_name"] = (sender.get("full_name") or "").strip() or sender.get("email", "")
    row["created_at"] = str(row.get("created_at", ""))
    return row


def send_pinned_public_message(email, message):
    """Replace the current pinned public message with a new one."""
    uid = user_id_for_email(email)
    if not uid:
        raise RuntimeError("User profile not found")
    table = get_supabase().table("user_chat_messages")
    table.delete().is_("recipient_id", "null").is_("group_id", "null").eq("is_pinned", True).execute()
    table.insert({
        "sender_id": uid,
        "recipient_id": None,
        "message": message.strip(),
        "is_pinned": True,
    }).execute()


def send_chat_message(email, recipient_id, message, group_id=None):
    """Send a message to public chat, a private user, or a group."""
    uid = user_id_for_email(email)
    if not uid:
        raise RuntimeError("User profile not found")
    if group_id is not None:
        membership = _data(
            get_supabase().table("chat_group_members")
            .select("group_id").eq("group_id", int(group_id)).eq("user_id", uid).limit(1).execute()
        )
        if not membership:
            raise PermissionError("User is not a member of this chat group")
    payload = {
        "sender_id": uid,
        "recipient_id": recipient_id,
        "group_id": int(group_id) if group_id is not None else None,
        "message": message.strip(),
        "is_pinned": False,
    }
    get_supabase().table("user_chat_messages").insert(payload).execute()


def list_user_chat_groups(email):
    """Return chat groups the current user belongs to."""
    uid = user_id_for_email(email)
    if not uid:
        raise RuntimeError("User profile not found")
    memberships = _data(
        get_supabase().table("chat_group_members")
        .select("group_id").eq("user_id", uid).execute()
    )
    group_ids = [row["group_id"] for row in memberships]
    if not group_ids:
        return []
    groups = _data(
        get_supabase().table("chat_groups")
        .select("id,name,created_by,created_at")
        .in_("id", group_ids).order("created_at", desc=True).execute()
    )
    return groups


def create_chat_group(email, name, member_ids):
    """Create a group and add its creator plus the selected registered users."""
    uid = user_id_for_email(email)
    if not uid:
        raise RuntimeError("User profile not found")
    clean_name = str(name).strip()
    if not clean_name:
        raise ValueError("Group name is required")
    selected_ids = list(dict.fromkeys(str(member_id) for member_id in member_ids if str(member_id) != uid))
    valid_profiles = _data(
        get_supabase().table("profiles").select("id").in_("id", selected_ids).execute()
    ) if selected_ids else []
    valid_ids = {row["id"] for row in valid_profiles}
    if len(valid_ids) != len(selected_ids):
        raise ValueError("One or more selected users do not exist")
    created = _data(
        get_supabase().table("chat_groups")
        .insert({"name": clean_name, "created_by": uid})
        .select("id").execute()
    )
    if not created:
        raise RuntimeError("Group creation failed")
    group_id = created[0]["id"]
    members = [{"group_id": group_id, "user_id": member_id} for member_id in [uid] + selected_ids]
    try:
        get_supabase().table("chat_group_members").insert(members).execute()
    except Exception:
        logger.exception("Could not add members to new group; rolling back group")
        get_supabase().table("chat_groups").delete().eq("id", group_id).execute()
        raise
    return group_id


def create_livekit_participant_token(email, room_name):
    """Create a short-lived token for a signed-in app user to join one invited room."""
    from datetime import timedelta
    from livekit import api

    try:
        livekit_url = str(st.secrets["LIVEKIT_URL"]).strip()
        api_key = str(st.secrets["LIVEKIT_API_KEY"]).strip()
        api_secret = str(st.secrets["LIVEKIT_API_SECRET"]).strip()
    except KeyError as exc:
        raise RuntimeError("Missing LiveKit credentials in Streamlit Secrets") from exc

    if not livekit_url.startswith(("wss://", "ws://")) or not api_key or not api_secret:
        raise RuntimeError("Invalid LiveKit configuration")

    rows = _data(
        get_supabase().table("profiles")
        .select("id,email,full_name").eq("email", email.lower()).limit(1).execute()
    )
    if not rows:
        raise RuntimeError("User profile not found")
    profile = rows[0]
    token = (
        api.AccessToken(api_key, api_secret)
        .with_identity(str(profile["id"]))
        .with_name((profile.get("full_name") or profile.get("email") or "משתמש").strip())
        .with_ttl(timedelta(hours=2))
        .with_grants(api.VideoGrants(
            room_join=True,
            room=room_name,
            can_publish=True,
            can_subscribe=True,
            can_publish_data=True,
        ))
        .to_jwt()
    )
    return livekit_url, token, (profile.get("full_name") or profile.get("email") or "משתמש")


def load_website_links(email):
    uid = user_id_for_email(email)
    if not uid:
        return []
    rows = _data(
        get_supabase().table("user_website_links")
        .select("id,name,description,url")
        .eq("user_id", uid)
        .order("name")
        .execute()
    )
    return rows


def add_website_link(email, name, description, url):
    uid = user_id_for_email(email)
    if not uid:
        raise RuntimeError("User profile not found")
    get_supabase().table("user_website_links").insert({
        "user_id": uid,
        "name": name.strip(),
        "description": description.strip(),
        "url": url.strip(),
    }).execute()


def add_website_link_to_all(name, description, url):
    """Add the same website link to every currently registered user."""
    sb = get_supabase()
    profiles = _data(sb.table("profiles").select("id").execute())
    if not profiles:
        raise RuntimeError("No user profiles found")
    payload = [
        {
            "user_id": profile["id"],
            "name": name.strip(),
            "description": description.strip(),
            "url": url.strip(),
        }
        for profile in profiles
    ]
    sb.table("user_website_links").insert(payload).execute()
    return len(payload)


def delete_website_link(email, link_id):
    uid = user_id_for_email(email)
    if not uid:
        raise RuntimeError("User profile not found")
    get_supabase().table("user_website_links").delete().eq(
        "id", int(link_id)
    ).eq("user_id", uid).execute()


def load_user_events(email):
    uid = user_id_for_email(email)
    if not uid:
        return []
    rows = _data(
        get_supabase().table("user_schedule_events")
        .select("event_date,event_time,description")
        .eq("user_id", uid)
        .order("event_date")
        .order("event_time")
        .execute()
    )
    return [
        {
            "date": str(row["event_date"])[:10],
            "time": str(row["event_time"])[:5],
            "description": row["description"],
        }
        for row in rows
    ]


def add_schedule_event(email, event_date, event_time, description):
    uid = user_id_for_email(email)
    if not uid:
        raise RuntimeError("User profile not found")
    get_supabase().table("user_schedule_events").insert({
        "user_id": uid,
        "event_date": str(event_date),
        "event_time": event_time,
        "description": description,
    }).execute()


def load_recurring_events(email, day_name, day_number):
    uid = user_id_for_email(email)
    if not uid:
        return []
    rows = _data(
        get_supabase().table("user_recurring_events")
        .select("day,event_time,description")
        .eq("user_id", uid)
        .execute()
    )
    result = []
    hebrew_days = {
        0: {"שני", "יום שני", "בשני", "ביום שני"},
        1: {"שלישי", "יום שלישי", "בשלישי", "ביום שלישי"},
        2: {"רביעי", "יום רביעי", "ברביעי", "ביום רביעי"},
        3: {"חמישי", "יום חמישי", "בחמישי", "ביום חמישי"},
        4: {"שישי", "יום שישי", "בשישי", "ביום שישי"},
        5: {"שבת", "יום שבת", "בשבת", "ביום שבת"},
        6: {"ראשון", "יום ראשון", "בראשון", "ביום ראשון"},
    }
    english_days = {
        0: {"monday"}, 1: {"tuesday"}, 2: {"wednesday"},
        3: {"thursday"}, 4: {"friday"}, 5: {"saturday"}, 6: {"sunday"},
    }
    accepted = {str(day_number), str(day_number + 1), str(day_name).strip().lower()}
    accepted.update(value.lower() for value in hebrew_days.get(day_number, set()))
    accepted.update(english_days.get(day_number, set()))
    for row in rows:
        stored_day = str(row.get("day", "")).strip().lower()
        # Support older rows saved as a weekday name, a full Hebrew phrase,
        # an English weekday, or a numeric weekday (0-6 / 1-7).
        if stored_day in accepted:
            result.append({
                "time": str(row["event_time"])[:5],
                "description": row["description"],
            })
    return result


def list_recurring_events():
    """Return all recurring events with their owning email for manager administration."""
    sb = get_supabase()
    profiles = _data(sb.table("profiles").select("id,email").execute())
    email_by_id = {row["id"]: row["email"] for row in profiles}
    rows = _data(
        sb.table("user_recurring_events")
        .select("id,user_id,day,event_time,description")
        .order("day")
        .order("event_time")
        .execute()
    )
    return [
        {
            "id": row["id"],
            "email": email_by_id.get(row["user_id"], ""),
            "day": row["day"],
            "time": str(row["event_time"])[:5],
            "description": row["description"],
        }
        for row in rows
    ]


def add_recurring_event(email, day, event_time, description):
    uid = user_id_for_email(email)
    if not uid:
        raise RuntimeError("User profile not found")
    get_supabase().table("user_recurring_events").insert({
        "user_id": uid,
        "day": day,
        "event_time": event_time,
        "description": description.strip(),
    }).execute()


def update_recurring_event(event_id, email, day, event_time, description):
    uid = user_id_for_email(email)
    if not uid:
        raise RuntimeError("User profile not found")
    get_supabase().table("user_recurring_events").update({
        "user_id": uid,
        "day": day,
        "event_time": event_time,
        "description": description.strip(),
    }).eq("id", int(event_id)).execute()


def delete_recurring_event(event_id):
    get_supabase().table("user_recurring_events").delete().eq("id", int(event_id)).execute()



def reset_password_and_email_temporary(email):
    """Generate a random password, set it in Supabase Auth, and email it."""
    import secrets
    import smtplib
    from email.message import EmailMessage

    temporary_password = secrets.token_urlsafe(12)
    uid = user_id_for_email(email)
    if not uid:
        raise RuntimeError("User profile not found")

    get_supabase().auth.admin.update_user_by_id(
        uid,
        {"password": temporary_password},
    )

    smtp_user = st.secrets["email"]["sender_email"]
    smtp_pass = st.secrets["email"]["app_password"]
    msg = EmailMessage()
    msg["Subject"] = "סיסמה חדשה - עוזר לו״ז אישי"
    msg["From"] = smtp_user
    msg["To"] = email
    msg.set_content(
        "שלום,\n\n"
        "נוצרה עבורך סיסמה חדשה לחשבון שלך.\n"
        f"הסיסמה החדשה: {temporary_password}\n\n"
        "מומלץ להחליף אותה לאחר ההתחברות.\n"
        "אם לא ביקשת שינוי סיסמה, פנה למנהל המערכת."
    )
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(smtp_user, smtp_pass)
        smtp.send_message(msg)

def send_recovery_email(email):
    # Create a one-time recovery token and route it back to this Streamlit app.
    from urllib.parse import urlencode

    sb = get_supabase()
    app_url = str(st.secrets["APP_URL"]).strip().rstrip("/")
    generated = sb.auth.admin.generate_link({
        "type": "recovery",
        "email": email.lower(),
        "options": {"redirect_to": app_url},
    })
    properties = getattr(generated, "properties", None)
    token_hash = getattr(properties, "hashed_token", None) if properties else None
    if not token_hash:
        raise RuntimeError("Supabase did not return a recovery token")
    action_link = app_url + "/?" + urlencode({
        "token_hash": token_hash,
        "type": "recovery",
    })

    smtp_user = st.secrets["email"]["sender_email"]
    smtp_pass = st.secrets["email"]["app_password"]
    from email.message import EmailMessage
    import smtplib
    msg = EmailMessage()
    msg["Subject"] = 'איפוס סיסמה - עוזר לו"ז אישי'
    msg["From"] = smtp_user
    msg["To"] = email
    msg.set_content(
        "שלום,\n\nכדי לאפס את הסיסמה, פתח את הקישור החד-פעמי הבא:\n"
        + action_link
        + "\n\nאם לא ביקשת איפוס סיסמה, אפשר להתעלם מהודעה זו."
    )
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(smtp_user, smtp_pass)
        smtp.send_message(msg)


def migrate_google_sheets():
    """
    One-time import from the existing Google spreadsheet.
    Existing Supabase profiles are skipped; event tables for imported users are
    replaced to make a retry after an interrupted run safe.
    """
    import gspread

    sb = get_supabase()
    secrets_cfg = dict(st.secrets["connections"]["gsheets"])
    spreadsheet_ref = secrets_cfg.pop("spreadsheet")
    secrets_cfg.pop("type", None)
    gc = gspread.service_account_from_dict(secrets_cfg)
    spreadsheet = (
        gc.open_by_url(spreadsheet_ref)
        if str(spreadsheet_ref).startswith(("https://", "http://"))
        else gc.open_by_key(str(spreadsheet_ref))
    )

    users_ws = spreadsheet.worksheet("users")
    user_rows = users_ws.get_all_records()
    if not user_rows:
        raise RuntimeError("Google Sheets users worksheet is empty")
    headers = list(user_rows[0].keys())
    email_col = "email" if "email" in headers else "username"
    if email_col not in headers or "password" not in headers:
        raise RuntimeError("users worksheet must contain email and password columns")

    # Validate all source passwords before importing anything in this run.
    # Supabase Auth requires passwords of at least six characters.
    weak_password_emails = []
    for row in user_rows:
        candidate_email = str(row.get(email_col, "")).strip().lower()
        candidate_password = str(row.get("password", "")).strip()
        if candidate_email and "@" in candidate_email and candidate_password and len(candidate_password) < 6:
            weak_password_emails.append(candidate_email)
    if weak_password_emails:
        raise RuntimeError(
            "ההעברה נעצרה לפני תחילת הייבוא: נמצאו סיסמאות קצרות מ־6 תווים "
            "בגיליון users עבור: " + ", ".join(weak_password_emails) +
            ". יש לעדכן את הסיסמאות בגיליון ל־6 תווים לפחות ולנסות שוב."
        )

    imported = 0
    skipped = 0
    event_count = 0
    recurring_count = 0
    for row in user_rows:
        email = str(row.get(email_col, "")).strip().lower()
        password = str(row.get("password", "")).strip()
        if not email or "@" not in email or not password:
            skipped += 1
            continue
        manager_value = str(row.get("manager", "")).strip().lower()
        manager = manager_value in {"true", "1", "yes", "y", "כן", "admin", "manager"}

        existing = _data(sb.table("profiles").select("id").eq("email", email).limit(1).execute())
        if existing:
            uid = existing[0]["id"]
            skipped += 1
        else:
            created = sb.auth.admin.create_user({
                "email": email,
                "password": password,
                "email_confirm": True,
            })
            auth_user = getattr(created, "user", None)
            if auth_user is None:
                raise RuntimeError(f"Could not create Supabase Auth account for {email}")
            uid = auth_user.id
            sb.table("profiles").insert({
                "id": uid,
                "email": email,
                "manager": manager,
            }).execute()
            imported += 1

        # Preserve the manager flag from the source sheet.
        sb.table("profiles").update({"manager": manager}).eq("id", uid).execute()

        try:
            schedule_ws = spreadsheet.worksheet(email)
            schedule_rows = schedule_ws.get_all_records()
        except gspread.WorksheetNotFound:
            schedule_rows = []
        sb.table("user_schedule_events").delete().eq("user_id", uid).execute()
        payload = []
        for event in schedule_rows:
            event_date = str(event.get("date", "")).strip()[:10]
            event_time = str(event.get("time", "")).strip()[:5]
            description = str(event.get("description", "")).strip()
            if event_date and event_time and description:
                payload.append({
                    "user_id": uid,
                    "event_date": event_date,
                    "event_time": event_time,
                    "description": description,
                })
        if payload:
            sb.table("user_schedule_events").insert(payload).execute()
            event_count += len(payload)

        try:
            recurring_ws = spreadsheet.worksheet("recurring_events")
            recurring_rows = recurring_ws.get_all_records()
        except gspread.WorksheetNotFound:
            recurring_rows = []
        # Import recurring events for this user; delete first to make retries safe.
        sb.table("user_recurring_events").delete().eq("user_id", uid).execute()
        recurring_payload = []
        for event in recurring_rows:
            event_email = str(event.get("email", "")).strip().lower()
            if event_email != email:
                continue
            day = str(event.get("day", "")).strip()
            event_time = str(event.get("time", "")).strip()[:5]
            description = str(event.get("description", "")).strip()
            if day and event_time and description:
                recurring_payload.append({
                    "user_id": uid,
                    "day": day,
                    "event_time": event_time,
                    "description": description,
                })
        if recurring_payload:
            sb.table("user_recurring_events").insert(recurring_payload).execute()
            recurring_count += len(recurring_payload)

    return {
        "users_created": imported,
        "users_skipped": skipped,
        "events": event_count,
        "recurring_events": recurring_count,
    }


def complete_password_recovery(token_hash, new_password):
    """Verify a one-time recovery token and set the account password."""
    if len(new_password) < 6:
        raise ValueError("Password must contain at least six characters")
    from supabase import create_client
    url, key = _supabase_config()
    auth_client = create_client(url, key)
    auth_client.auth.verify_otp({
        "token_hash": token_hash,
        "type": "recovery",
    })
    auth_client.auth.update_user({"password": new_password})


# Online number-guessing matchmaking
def set_duel_searching(email, searching=True):
    uid = user_id_for_email(email)
    if not uid:
        raise RuntimeError("User profile not found")
    table = get_supabase().table("number_duel_presence")
    if searching:
        rows = _data(get_supabase().table("profiles").select("full_name,email").eq("id", uid).limit(1).execute())
        profile = rows[0] if rows else {}
        table.upsert({"user_id": uid, "display_name": profile.get("full_name") or profile.get("email") or email, "status": "searching", "updated_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()}, on_conflict="user_id").execute()
    else:
        table.delete().eq("user_id", uid).execute()


def list_duel_players(email):
    from datetime import datetime, timedelta, timezone
    uid = user_id_for_email(email)
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=120)).isoformat()
    rows = _data(get_supabase().table("number_duel_presence").select("user_id,display_name").eq("status", "searching").gte("updated_at", cutoff).neq("user_id", uid).order("updated_at", desc=True).execute())
    return [{"id": r["user_id"], "name": r.get("display_name") or "שחקן"} for r in rows]


def create_duel_request(email, opponent_id):
    uid = user_id_for_email(email)
    if not uid or uid == opponent_id:
        raise ValueError("Invalid opponent")
    rows = _data(get_supabase().table("number_duel_requests").insert({"from_user_id": uid, "to_user_id": opponent_id, "status": "pending"}).select("id").execute())
    return rows[0]["id"]


def list_duel_requests(email):
    uid = user_id_for_email(email)
    rows = _data(get_supabase().table("number_duel_requests").select("id,from_user_id").eq("to_user_id", uid).eq("status", "pending").order("created_at", desc=True).execute())
    result = []
    for row in rows:
        profiles = _data(get_supabase().table("profiles").select("full_name,email").eq("id", row["from_user_id"]).limit(1).execute())
        p = profiles[0] if profiles else {}
        result.append({"id": row["id"], "from_name": p.get("full_name") or p.get("email") or "שחקן"})
    return result


def respond_duel_request(email, request_id, accept):
    uid = user_id_for_email(email)
    rows = _data(get_supabase().table("number_duel_requests").select("id,from_user_id,to_user_id").eq("id", request_id).eq("to_user_id", uid).eq("status", "pending").limit(1).execute())
    if not rows:
        raise RuntimeError("Request is no longer pending")
    req = rows[0]
    if not accept:
        get_supabase().table("number_duel_requests").update({"status": "rejected"}).eq("id", request_id).execute()
        return None
    import random
    games = _data(get_supabase().table("number_duel_games").insert({"player1_id": req["from_user_id"], "player2_id": req["to_user_id"], "secret_number": random.randint(1, 100), "min_possible": 1, "max_possible": 100, "turn_user_id": req["from_user_id"], "guesses": [], "status": "playing"}).select("id").execute())
    get_supabase().table("number_duel_requests").update({"status": "accepted", "game_id": games[0]["id"]}).eq("id", request_id).execute()
    return games[0]["id"]


def get_active_duel(email):
    uid = user_id_for_email(email)
    rows = _data(get_supabase().table("number_duel_games").select("*").or_(f"player1_id.eq.{uid},player2_id.eq.{uid}").eq("status", "playing").order("created_at", desc=True).limit(1).execute())
    if not rows:
        return None
    game = rows[0]
    for key, pid in (("player1_name", game["player1_id"]), ("player2_name", game["player2_id"])):
        profiles = _data(get_supabase().table("profiles").select("full_name,email").eq("id", pid).limit(1).execute())
        p = profiles[0] if profiles else {}
        game[key] = p.get("full_name") or p.get("email") or "שחקן"
    return game


def submit_duel_guess(email, game_id, guess):
    uid = user_id_for_email(email)
    rows = _data(get_supabase().table("number_duel_games").select("*").eq("id", game_id).eq("status", "playing").limit(1).execute())
    if not rows:
        raise RuntimeError("Game is not active")
    game = rows[0]
    if uid not in (game["player1_id"], game["player2_id"]) or game["turn_user_id"] != uid:
        raise PermissionError("Not your turn")
    low, high, secret = int(game["min_possible"]), int(game["max_possible"]), int(game["secret_number"])
    guess = int(guess)
    if not low <= guess <= high:
        raise ValueError("Guess outside range")
    guesses = list(game.get("guesses") or [])
    profiles = _data(get_supabase().table("profiles").select("full_name,email").eq("id", uid).limit(1).execute())
    p = profiles[0] if profiles else {}
    name = p.get("full_name") or p.get("email") or "שחקן"
    if guess == secret:
        guesses.append({"player_id": uid, "player_name": name, "guess": guess, "hint": "נכון!"})
        get_supabase().table("number_duel_games").update({"guesses": guesses, "status": "finished", "winner_id": uid}).eq("id", game_id).eq("turn_user_id", uid).execute()
        opponent_id = game["player2_id"] if uid == game["player1_id"] else game["player1_id"]
        opponent_profiles = _data(get_supabase().table("profiles").select("email").eq("id", opponent_id).limit(1).execute())
        if opponent_profiles and opponent_profiles[0].get("email"):
            record_game_result(email, "guess_battle", outcome="win")
            record_game_result(opponent_profiles[0]["email"], "guess_battle", outcome="loss")
        return "won"
    if guess < secret:
        low, hint = guess + 1, "נמוך מדי"
    else:
        high, hint = guess - 1, "גבוה מדי"
    guesses.append({"player_id": uid, "player_name": name, "guess": guess, "hint": hint})
    opponent = game["player2_id"] if uid == game["player1_id"] else game["player1_id"]
    get_supabase().table("number_duel_games").update({"guesses": guesses, "min_possible": low, "max_possible": high, "turn_user_id": opponent}).eq("id", game_id).eq("turn_user_id", uid).execute()
    return "continue"

# Personal game records and high scores
def get_game_stats(email):
    uid = user_id_for_email(email)
    if not uid:
        raise RuntimeError("User profile not found")
    rows = _data(
        get_supabase().table("user_game_stats")
        .select("game_key,best_score,games_played,wins,losses")
        .eq("user_id", uid)
        .execute()
    )
    return {row["game_key"]: row for row in rows}


def record_game_result(email, game_key, score=0, outcome=None):
    """Persist one completed game for the signed-in user."""
    allowed_games = {"snake", "doodle_jump", "guess_battle"}
    if game_key not in allowed_games:
        raise ValueError("Unknown game")
    if outcome not in (None, "win", "loss"):
        raise ValueError("Unknown game outcome")
    uid = user_id_for_email(email)
    if not uid:
        raise RuntimeError("User profile not found")
    sb = get_supabase()
    rows = _data(
        sb.table("user_game_stats")
        .select("best_score,games_played,wins,losses")
        .eq("user_id", uid)
        .eq("game_key", game_key)
        .limit(1)
        .execute()
    )
    old = rows[0] if rows else {}
    new_score = max(int(old.get("best_score") or 0), int(score or 0))
    games_played = int(old.get("games_played") or 0) + 1
    wins = int(old.get("wins") or 0) + (1 if outcome == "win" else 0)
    losses = int(old.get("losses") or 0) + (1 if outcome == "loss" else 0)
    sb.table("user_game_stats").upsert({
        "user_id": uid,
        "game_key": game_key,
        "best_score": new_score,
        "games_played": games_played,
        "wins": wins,
        "losses": losses,
        "updated_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
    }, on_conflict="user_id,game_key").execute()
    return {"best_score": new_score, "games_played": games_played, "wins": wins, "losses": losses}


# Avatar and original collectible-creature game
BRAINROT_ITEMS = {
    "broom": {"name": "🧹 מטאטא", "price": 250},
    "cosmic_cat": {"name": "🐱 חתול קוסמי", "price": 500},
    "neon_frog": {"name": "🐸 צפרדע ניאון", "price": 750},
    "golden_duck": {"name": "🦆 ברווז זהב", "price": 1200},
    "rocket": {"name": "🚀 רקטה", "price": 1800},
}

def get_avatar(email):
    uid = user_id_for_email(email)
    if not uid:
        raise RuntimeError("User profile not found")
    rows = _data(get_supabase().table("player_avatars").select("*").eq("user_id", uid).limit(1).execute())
    if rows:
        row = rows[0]
        style = row.get("avatar_style") or {}
        return {"color": row.get("color", "#55c96b"), "accessory": row.get("accessory", "none"), "style": style, **style}
    return {"color": "#55c96b", "accessory": "none", "style": {}}

def save_avatar(email, color, accessory, style=None):
    uid = user_id_for_email(email)
    if not uid:
        raise RuntimeError("User profile not found")
    payload = {"user_id": uid, "color": color, "accessory": accessory}
    if style is not None:
        payload["avatar_style"] = style
    get_supabase().table("player_avatars").upsert(payload).execute()

def get_brainrot_profile(email):
    uid = user_id_for_email(email)
    if not uid:
        raise RuntimeError("User profile not found")
    sb = get_supabase()
    rows = _data(sb.table("brainrot_players").select("coins").eq("user_id", uid).limit(1).execute())
    if not rows:
        sb.table("brainrot_players").insert({"user_id": uid, "coins": 100}).execute()
        coins = 100
    else:
        coins = int(rows[0].get("coins", 0))
    inventory = _data(sb.table("brainrot_inventory").select("id,item_key,acquired_at").eq("user_id", uid).order("acquired_at", desc=True).execute())
    return {"coins": coins, "inventory": inventory}

def collect_brainrot_coins(email, amount=25):
    uid = user_id_for_email(email)
    if not uid:
        raise RuntimeError("User profile not found")
    sb = get_supabase()
    profile = _data(sb.table("brainrot_players").select("coins").eq("user_id", uid).limit(1).execute())
    if not profile:
        sb.table("brainrot_players").insert({"user_id": uid, "coins": 100}).execute()
        current = 100
    else:
        current = int(profile[0].get("coins", 0))
    new_total = current + max(0, int(amount))
    sb.table("brainrot_players").update({"coins": new_total}).eq("user_id", uid).execute()
    return new_total

def buy_brainrot_item(email, item_key, free=False):
    if item_key not in BRAINROT_ITEMS:
        raise ValueError("Unknown game item")
    uid = user_id_for_email(email)
    if not uid:
        raise RuntimeError("User profile not found")
    sb = get_supabase()
    profile = _data(sb.table("brainrot_players").select("coins").eq("user_id", uid).limit(1).execute())
    if not profile:
        sb.table("brainrot_players").insert({"user_id": uid, "coins": 100}).execute()
        coins = 100
    else:
        coins = int(profile[0].get("coins", 0))
    price = 0 if free else int(BRAINROT_ITEMS[item_key]["price"])
    if coins < price:
        raise ValueError("אין מספיק מטבעות")
    if price:
        sb.table("brainrot_players").update({"coins": coins-price}).eq("user_id", uid).execute()
    sb.table("brainrot_inventory").insert({"user_id": uid, "item_key": item_key}).execute()
    return coins-price

def list_brainrot_players():
    rows = _data(get_supabase().table("profiles").select("id,email,full_name,manager").order("email").execute())
    for row in rows:
        row["display_name"] = (row.get("full_name") or "").strip() or row.get("email", "")
        inv = _data(get_supabase().table("brainrot_inventory").select("item_key").eq("user_id", row["id"]).execute())
        row["items_count"] = len(inv)
    return rows

def manager_award_brainrot_item(manager_email, target_user_id, item_key):
    if not is_manager(manager_email):
        raise PermissionError("Manager access required")
    if item_key not in BRAINROT_ITEMS:
        raise ValueError("Unknown game item")
    get_supabase().table("brainrot_inventory").insert({"user_id": target_user_id, "item_key": item_key}).execute()


def get_brainrot_player_inventory(target_user_id):
    """Return the public collectible list for a player's base."""
    rows = _data(
        get_supabase().table("brainrot_inventory")
        .select("id,item_key,acquired_at")
        .eq("user_id", target_user_id)
        .order("acquired_at", desc=True)
        .execute()
    )
    return rows


def steal_brainrot_item(thief_email, target_user_id, inventory_id):
    """Transfer one collectible from another player's inventory."""
    thief_id = user_id_for_email(thief_email)
    if not thief_id:
        raise RuntimeError("User profile not found")
    if thief_id == target_user_id:
        raise ValueError("אי אפשר לגנוב מהבסיס של עצמך")
    sb = get_supabase()
    rows = _data(
        sb.table("brainrot_inventory")
        .select("id,item_key")
        .eq("id", inventory_id)
        .eq("user_id", target_user_id)
        .limit(1)
        .execute()
    )
    if not rows:
        raise ValueError("היצור כבר לא נמצא בבסיס הזה")
    collectible = rows[0]
    deleted = _data(
        sb.table("brainrot_inventory")
        .delete()
        .eq("id", inventory_id)
        .eq("user_id", target_user_id)
        .select("id")
        .execute()
    )
    if not deleted:
        raise RuntimeError("לא ניתן להעביר את היצור. נסה שוב.")
    sb.table("brainrot_inventory").insert({
        "user_id": thief_id,
        "item_key": collectible["item_key"],
    }).execute()
    return collectible["item_key"]

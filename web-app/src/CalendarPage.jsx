import { useCallback, useEffect, useMemo, useState } from "react";
import { CalendarDays, Clock3, Plus, RefreshCw } from "lucide-react";
import { supabase } from "./supabase.js";

const dayNames = ["שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת", "ראשון"];
const englishDays = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"];
const hebrewAliases = [
  ["שני", "יום שני", "בשני", "ביום שני"],
  ["שלישי", "יום שלישי", "בשלישי", "ביום שלישי"],
  ["רביעי", "יום רביעי", "ברביעי", "ביום רביעי"],
  ["חמישי", "יום חמישי", "בחמישי", "ביום חמישי"],
  ["שישי", "יום שישי", "בשישי", "ביום שישי"],
  ["שבת", "יום שבת", "בשבת", "ביום שבת"],
  ["ראשון", "יום ראשון", "בראשון", "ביום ראשון"]
];
const todayString = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")}`;
};
const weekdayIndex = (date) => (new Date(`${date}T12:00:00`).getDay() + 6) % 7;
const timeText = (value) => String(value || "").slice(0,5);

export default function CalendarPage({ currentUser }) {
  const [selectedDate, setSelectedDate] = useState(todayString);
  const [events, setEvents] = useState([]);
  const [recurring, setRecurring] = useState([]);
  const [description, setDescription] = useState("");
  const [eventTime, setEventTime] = useState("17:00");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState("");

  const load = useCallback(async () => {
    if (!currentUser?.id) return;
    setLoading(true);
    setMessage("");
    const [eventResult, recurringResult] = await Promise.all([
      supabase.from("user_schedule_events")
        .select("id,event_date,event_time,description")
        .eq("user_id", currentUser.id)
        .order("event_date").order("event_time"),
      supabase.from("user_recurring_events")
        .select("id,day,event_time,description")
        .eq("user_id", currentUser.id)
        .order("event_time")
    ]);
    if (eventResult.error || recurringResult.error) {
      setMessage(`לא ניתן לטעון את היומן: ${eventResult.error?.message || recurringResult.error?.message}`);
    } else {
      setEvents(eventResult.data || []);
      setRecurring(recurringResult.data || []);
    }
    setLoading(false);
  }, [currentUser?.id]);

  useEffect(() => { load(); }, [load]);

  const dayNumber = weekdayIndex(selectedDate);
  const dayRecurring = useMemo(() => {
    const accepted = new Set([
      String(dayNumber), String(dayNumber + 1), englishDays[dayNumber],
      ...hebrewAliases[dayNumber]
    ].map(v => String(v).trim().toLowerCase()));
    return recurring.filter(item => accepted.has(String(item.day || "").trim().toLowerCase()));
  }, [recurring, dayNumber]);

  const dayEvents = useMemo(() => events.filter(item => String(item.event_date).slice(0,10) === selectedDate), [events, selectedDate]);

  const addEvent = async (e) => {
    e.preventDefault();
    if (!description.trim() || !currentUser?.id) return;
    setSaving(true);
    setMessage("");
    const { error } = await supabase.from("user_schedule_events").insert({
      user_id: currentUser.id,
      event_date: selectedDate,
      event_time: eventTime,
      description: description.trim()
    });
    setSaving(false);
    if (error) {
      setMessage(`לא ניתן לשמור את האירוע: ${error.message}`);
      return;
    }
    setDescription("");
    setMessage("האירוע נשמר בהצלחה.");
    await load();
  };

  const deleteEvent = async (id) => {
    const { error } = await supabase.from("user_schedule_events")
      .delete().eq("id", id).eq("user_id", currentUser.id);
    if (error) setMessage(`לא ניתן למחוק את האירוע: ${error.message}`);
    else { setMessage("האירוע נמחק."); await load(); }
  };

  return (
    <section className="calendar-page" dir="rtl">
      <div className="calendar-toolbar">
        <div><span className="eyebrow"><CalendarDays size={15}/> היומן האישי שלך</span><h2>האירועים שלי</h2><p>האירועים האישיים והקבועים שלך, מתוך הנתונים הקיימים.</p></div>
        <button className="calendar-refresh" onClick={load} disabled={loading}><RefreshCw size={16}/> רענון</button>
      </div>
      <div className="calendar-date-card">
        <label htmlFor="calendar-date">בחירת תאריך</label>
        <input id="calendar-date" type="date" value={selectedDate} onChange={e=>setSelectedDate(e.target.value)}/>
        <strong>{dayNames[dayNumber]}</strong>
      </div>
      <form className="calendar-add-card" onSubmit={addEvent}>
        <h3><Plus size={18}/> הוספת אירוע</h3>
        <div className="calendar-form-grid">
          <label>תיאור האירוע<input value={description} onChange={e=>setDescription(e.target.value)} placeholder="למשל: מסיבה אצל חברים" required maxLength={180}/></label>
          <label>שעה<input type="time" value={eventTime} onChange={e=>setEventTime(e.target.value)} required/></label>
        </div>
        <button className="primary-button" type="submit" disabled={saving || !description.trim()}>{saving ? "שומרים…" : "שמירת האירוע"}</button>
      </form>
      {message && <p className="calendar-message" role="status">{message}</p>}
      <div className="calendar-lists">
        <section className="calendar-list-card">
          <h3><CalendarDays size={18}/> אירועים בתאריך שנבחר</h3>
          {loading ? <p className="calendar-empty">טוענים אירועים…</p> : dayEvents.length ? dayEvents.map(event=>(
            <article className="calendar-event" key={event.id}>
              <span className="calendar-event-time"><Clock3 size={14}/>{timeText(event.event_time)}</span>
              <strong>{event.description}</strong>
              <button onClick={()=>deleteEvent(event.id)} aria-label="מחיקת אירוע">מחיקה</button>
            </article>
          )) : <p className="calendar-empty">אין אירועים אישיים בתאריך הזה.</p>}
        </section>
        <section className="calendar-list-card">
          <h3><RefreshCw size={17}/> אירועים קבועים ביום {dayNames[dayNumber]}</h3>
          {loading ? <p className="calendar-empty">טוענים אירועים…</p> : dayRecurring.length ? dayRecurring.map(event=>(
            <article className="calendar-event recurring-event" key={event.id}>
              <span className="calendar-event-time"><Clock3 size={14}/>{timeText(event.event_time)}</span>
              <strong>{event.description}</strong>
              <span className="recurring-label">קבוע</span>
            </article>
          )) : <p className="calendar-empty">אין אירועים קבועים ביום הזה.</p>}
        </section>
      </div>
    </section>
  );
}

// Main application shell
import { useEffect, useState } from "react";
import CalendarPage from "./CalendarPage.jsx";
import {
  CalendarDays, Gamepad2, MessageCircle, Globe2, UserRound,
  Bell, ChevronLeft, Sparkles, Clock3, Plus, Menu, X, ShieldCheck, Save, Mail, KeyRound, LogOut
} from "lucide-react";

const sections = [
  { id: "home", label: "ראשי", icon: Sparkles },
  { id: "calendar", label: "יומן", icon: CalendarDays },
  { id: "games", label: "משחקים", icon: Gamepad2 },
  { id: "chat", label: "צ׳אט", icon: MessageCircle },
  { id: "links", label: "קישורים", icon: Globe2 },
  { id: "profile", label: "הפרופיל שלי", icon: UserRound }
];

const descriptions = {
  calendar: ["היומן האישי שלך", "כאן יופיעו האירועים האישיים והקבועים שלך."],
  games: ["מרכז המשחקים", "כאן יופיעו המשחקים והשיאים ששמורים בחשבון שלך."],
  chat: ["הצ׳אט שלך", "כאן יופיעו השיחות האישיות, הקבוצות והצ׳אט הציבורי."],
  links: ["הקישורים שלי", "כאן יופיעו קישורי האתרים ששמרת."],
  profile: ["הפרופיל שלי", "כאן יהיו פרטי החשבון והגדרות המשתמש."]
};

function App({ currentUser, onSignOut }) {
  const [active, setActive] = useState("home");
  const [profileName, setProfileName] = useState(currentUser?.user_metadata?.full_name || currentUser?.user_metadata?.name || "");
  const [profileBusy, setProfileBusy] = useState(false);
  const [profileMessage, setProfileMessage] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);
  const [installPrompt, setInstallPrompt] = useState(null);

  useEffect(() => {
    const handleInstallPrompt = (event) => {
      event.preventDefault();
      setInstallPrompt(event);
    };
    window.addEventListener("beforeinstallprompt", handleInstallPrompt);
    return () => window.removeEventListener("beforeinstallprompt", handleInstallPrompt);
  }, []);

  const go = (id) => {
    setActive(id);
    setMenuOpen(false);
  };

  const install = async () => {
    if (!installPrompt) return;
    await installPrompt.prompt();
    setInstallPrompt(null);
  };

  const activeItem = sections.find((item) => item.id === active);
  const ActiveIcon = activeItem?.icon || Sparkles;

  return (
    <div className="app-shell">
      <aside className={`sidebar ${menuOpen ? "sidebar-open" : ""}`}>
        <div className="brand">
          <div className="brand-mark"><CalendarDays size={23} /></div>
          <div><strong>יומן ומשחקים</strong><span>המרחב האישי שלך</span></div>
          <button className="close-menu icon-button" onClick={() => setMenuOpen(false)} aria-label="סגור תפריט"><X /></button>
        </div>
        <div className="nav-caption">התפריט שלי</div>
        <nav>
          {sections.map(({ id, label, icon: Icon }) => (
            <button key={id} className={`nav-link ${active === id ? "selected" : ""}`} onClick={() => go(id)}>
              <Icon size={19} /><span>{label}</span>{active === id && <ChevronLeft size={16} />}
            </button>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <div className="secure-note"><ShieldCheck size={17} /><span>המידע שלך נשאר פרטי ומאובטח</span></div>
          <span className="version">גרסה ראשונית · 0.1</span>
        </div>
      </aside>

      {menuOpen && <button className="scrim" onClick={() => setMenuOpen(false)} aria-label="סגור תפריט" />}

      <main className="main-area">
        <header className="topbar">
          <button className="icon-button mobile-menu" onClick={() => setMenuOpen(true)} aria-label="פתח תפריט"><Menu /></button>
          <div className="breadcrumb"><span>המרחב שלי</span><ChevronLeft size={15} /><strong>{activeItem?.label || "ראשי"}</strong></div>
          <div className="top-actions">
            {installPrompt && <button className="install-button" onClick={install}>התקנת האפליקציה</button>}
            <button className="icon-button notification" aria-label="התראות"><Bell size={19} /></button>
            <div className="user-chip"><div className="avatar">{(currentUser?.email || "א").slice(0,1).toUpperCase()}</div><button className="signout-button" onClick={onSignOut}>יציאה</button></div>
          </div>
        </header>

        {active === "home" ? (
          <div className="page-content">
            <section className="welcome">
              <div className="welcome-copy">
                <span className="eyebrow"><Sparkles size={15} /> הכל במקום אחד</span>
                <h1>ברוכים הבאים 👋</h1>
                <p>היומן, המשחקים והאנשים שלך — במרחב אחד פשוט ונוח.</p>
              </div>
              <div className="welcome-art"><div className="art-orbit orbit-one" /><div className="art-orbit orbit-two" /><CalendarDays size={76} strokeWidth={1.25} /></div>
            </section>

            <div className="section-heading"><div><h2>מה תרצה לעשות?</h2><p>בחר אזור כדי להתחיל</p></div></div>
            <section className="feature-grid">
              <button className="feature-card calendar-card" onClick={() => go("calendar")}>
                <div className="feature-icon"><CalendarDays size={24} /></div><span className="feature-kicker">תכנון וסדר</span><h3>היומן שלי</h3><p>אירועים אישיים, משימות ותזכורות במקום אחד.</p><span className="card-action">כניסה ליומן <ChevronLeft size={16} /></span>
              </button>
              <button className="feature-card games-card" onClick={() => go("games")}>
                <div className="feature-icon"><Gamepad2 size={24} /></div><span className="feature-kicker">זמן ליהנות</span><h3>משחקים</h3><p>כל המשחקים שלך והשיאים שצברת.</p><span className="card-action">למשחקים <ChevronLeft size={16} /></span>
              </button>
              <button className="feature-card chat-card" onClick={() => go("chat")}>
                <div className="feature-icon"><MessageCircle size={24} /></div><span className="feature-kicker">נשארים בקשר</span><h3>צ׳אט</h3><p>שיחות אישיות, קבוצות והודעות לכולם.</p><span className="card-action">פתיחת הצ׳אט <ChevronLeft size={16} /></span>
              </button>
              <button className="feature-card links-card" onClick={() => go("links")}>
                <div className="feature-icon"><Globe2 size={24} /></div><span className="feature-kicker">האתרים שלי</span><h3>קישורים</h3><p>גישה מהירה לאתרים ששמרת.</p><span className="card-action">לכל הקישורים <ChevronLeft size={16} /></span>
              </button>
            </section>

            <section className="bottom-panels">
              <div className="panel quick-panel"><div className="panel-icon"><Clock3 size={20} /></div><div><h3>מתחילים בקלות</h3><p>בחר יומן כדי לבדוק מה מתוכנן, או היכנס למשחקים להפסקה קצרה.</p></div></div>
              <div className="panel tip-panel"><div className="panel-icon"><ShieldCheck size={20} /></div><div><h3>החשבון שלך נשאר שלך</h3><p>במעבר לגרסה החדשה נשמור על החשבונות והמידע הקיימים.</p></div></div>
            </section>
          </div>
        ) : (
          <div className="page-content subpage">
            <button className="back-link" onClick={() => go("home")}><ChevronLeft size={17} /> חזרה למסך הראשי</button>
            <div className="subpage-heading"><div className="large-feature-icon"><ActiveIcon size={28} /></div><div><span className="eyebrow">המרחב האישי שלך</span><h1>{descriptions[active]?.[0]}</h1><p>{descriptions[active]?.[1]}</p></div></div>
            {active === "calendar" ? (
              <CalendarPage currentUser={currentUser} />
            ) : active === "profile" ? (
              <section className="profile-layout" dir="rtl">
                <div className="profile-card">
                  <div className="profile-avatar-large">{(profileName || currentUser?.email || "א").slice(0, 1).toUpperCase()}</div>
                  <h2>{profileName.trim() || "הפרופיל שלי"}</h2>
                  <p>פרטי החשבון שלך</p>
                  <div className="profile-detail"><Mail size={17}/><div><span>כתובת אימייל</span><strong>{currentUser?.email || "לא זמינה"}</strong></div></div>
                  <div className="profile-detail"><ShieldCheck size={17}/><div><span>מצב החשבון</span><strong>מחובר ומאומת</strong></div></div>
                </div>
                <div className="profile-card profile-edit-card">
                  <span className="eyebrow"><UserRound size={15}/> הגדרות אישיות</span>
                  <h2>עריכת הפרופיל</h2>
                  <label className="profile-label" htmlFor="profile-name">השם שיוצג באפליקציה</label>
                  <input id="profile-name" className="profile-input" value={profileName} maxLength={60} onChange={(e) => setProfileName(e.target.value)} placeholder="איך להציג את השם שלך?"/>
                  <button className="primary-button profile-save" disabled={profileBusy || !profileName.trim()} onClick={async () => {
                    setProfileBusy(true); setProfileMessage("");
                    const { supabase } = await import("./supabase.js");
                    const { error } = await supabase.auth.updateUser({ data: { full_name: profileName.trim(), name: profileName.trim() } });
                    setProfileBusy(false);
                    setProfileMessage(error ? "לא הצלחנו לשמור את השם. נסה שוב." : "השם עודכן בהצלחה.");
                  }}><Save size={16}/>{profileBusy ? "שומרים…" : "שמירת שינויים"}</button>
                  {profileMessage && <p className="profile-feedback" role="status">{profileMessage}</p>}
                  <div className="profile-divider"/>
                  <h3>אבטחת החשבון</h3>
                  <p className="profile-help">אפשר לשלוח לכתובת האימייל שלך קישור מאובטח לאיפוס הסיסמה.</p>
                  <button className="secondary-button" onClick={async () => {
                    setProfileBusy(true); setProfileMessage("");
                    const { supabase } = await import("./supabase.js");
                    const { error } = await supabase.auth.resetPasswordForEmail(currentUser.email, { redirectTo: window.location.origin });
                    setProfileBusy(false);
                    setProfileMessage(error ? "לא ניתן לשלוח קישור לאיפוס כרגע." : "נשלח קישור לאיפוס סיסמה, אם כתובת האימייל זמינה במערכת.");
                  }} disabled={profileBusy}><KeyRound size={16}/> שליחת קישור לאיפוס סיסמה</button>
                  <button className="profile-logout" onClick={onSignOut}><LogOut size={16}/> יציאה מהחשבון</button>
                </div>
                <div className="profile-note"><ShieldCheck size={17}/> השם נשמר בפרטי החשבון של Supabase Auth. הוא עדיין לא מסונכרן עם שם הפרופיל ביומן הישן; חיבור הנתונים ותמונת הדמות ייעשה לאחר הגדרת הרשאות בטוחות למסד הנתונים.</div>
              </section>
            ) : (
            <div className="coming-soon"><div className="coming-icon"><Sparkles size={26} /></div><h2>מכינים את האזור הזה עבורך</h2><p>זהו שלד הממשק החדש. בשלב הבא נחבר לכאן את הנתונים והפעולות מהמערכת הקיימת.</p><button className="primary-button" onClick={() => go("home")}>חזרה למסך הראשי <ChevronLeft size={17} /></button></div>
            )}
          </div>
        )}
      </main>

      <nav className="mobile-nav">
        {sections.slice(0, 5).map(({ id, label, icon: Icon }) => (
          <button key={id} className={active === id ? "mobile-selected" : ""} onClick={() => go(id)}><Icon size={20} /><span>{label}</span></button>
        ))}
      </nav>
    </div>
  );
}

export default App;

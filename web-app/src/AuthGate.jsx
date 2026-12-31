import { useEffect, useState } from "react";
import { supabase, hasSupabaseConfig } from "./supabase.js";
import { LockKeyhole, Mail, ShieldCheck, CalendarDays } from "lucide-react";
import App from "./App.jsx";

export default function AuthGate() {
  const [session,setSession]=useState(null), [loading,setLoading]=useState(true);
  const [email,setEmail]=useState(""), [password,setPassword]=useState("");
  const [busy,setBusy]=useState(false), [message,setMessage]=useState("");
  useEffect(()=>{
    if(!supabase){setLoading(false);return;}
    let alive=true;
    supabase.auth.getSession().then(({data,error})=>{
      if(!alive)return;
      if(error)setMessage("לא ניתן לבדוק את מצב ההתחברות כרגע.");
      setSession(data?.session??null);setLoading(false);
    });
    const {data:listener}=supabase.auth.onAuthStateChange((_event,s)=>{setSession(s);setLoading(false);});
    return()=>{alive=false;listener.subscription.unsubscribe();};
  },[]);
  const signIn=async(e)=>{
    e.preventDefault();setBusy(true);setMessage("");
    const {error}=await supabase.auth.signInWithPassword({email:email.trim().toLowerCase(),password});
    setBusy(false);if(error)setMessage("ההתחברות נכשלה. בדוק את כתובת האימייל והסיסמה.");
  };
  const reset=async()=>{
    if(!email.trim()){setMessage("כתוב תחילה את כתובת האימייל שלך.");return;}
    setBusy(true);const {error}=await supabase.auth.resetPasswordForEmail(email.trim().toLowerCase(),{redirectTo:window.location.origin});setBusy(false);
    setMessage(error?"לא ניתן לשלוח כרגע קישור לאיפוס סיסמה.":"אם הכתובת קיימת במערכת, יישלח אליה קישור לאיפוס הסיסמה.");
  };
  if(loading)return <div className="auth-loading">טוענים את החשבון שלך…</div>;
  if(session)return <App currentUser={session.user} onSignOut={()=>supabase.auth.signOut()}/>;
  return <main className="auth-screen" dir="rtl"><section className="auth-card">
    <div className="auth-logo"><CalendarDays size={30}/></div><span className="auth-eyebrow"><ShieldCheck size={15}/> המרחב האישי שלך</span>
    <h1>ברוכים הבאים</h1><p className="auth-subtitle">התחבר כדי להיכנס ליומן, למשחקים ולצ׳אט שלך.</p>
    {!hasSupabaseConfig?<div className="auth-warning"><strong>נדרש חיבור ל־Supabase</strong><p>יש להגדיר את כתובת הפרויקט ואת המפתח הציבורי בהגדרות הפרסום. אין להכניס מפתח service_role או secret.</p></div>:
    <form className="auth-form" onSubmit={signIn}>
      <label htmlFor="login-email"><Mail size={16}/> כתובת אימייל</label><input id="login-email" type="email" autoComplete="username" required value={email} onChange={e=>setEmail(e.target.value)} placeholder="name@example.com"/>
      <label htmlFor="login-password"><LockKeyhole size={16}/> סיסמה</label><input id="login-password" type="password" autoComplete="current-password" required value={password} onChange={e=>setPassword(e.target.value)} placeholder="הסיסמה שלך"/>
      <button className="auth-submit" type="submit" disabled={busy}>{busy?"מתחברים…":"כניסה לחשבון"}</button><button className="auth-reset" type="button" disabled={busy} onClick={reset}>שכחתי סיסמה</button>
    </form>}
    {message&&<p className="auth-message" role="status">{message}</p>}
    <div className="auth-footnote"><ShieldCheck size={15}/> הכניסה משתמשת במערכת החשבונות הקיימת.</div>
  </section></main>;
}

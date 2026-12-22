import streamlit as st
import streamlit.components.v1 as components
import json

st.set_page_config(
    page_title="Minecraft - עולם הבנייה",
    page_icon="🧱",
    layout="wide",
    initial_sidebar_state="collapsed",
)

st.markdown(
    """
    <style>
    #MainMenu, footer, header {visibility: hidden;}
    .block-container {padding-top: 1.2rem; padding-bottom: 1rem; max-width: 1400px;}
    </style>
    """,
    unsafe_allow_html=True,
)

st.title("🧱 עולם הבנייה")
st.caption("משחק בנייה תלת־ממדי עצמאי")

def render_build_game():
    st.caption("גרור את העכבר בתוך העולם כדי להסתכל לצדדים ולמעלה/למטה. לחיצה קצרה מוסיפה בלוק, לחיצה ימנית מסירה. תנועה: החיצים או W/A/S/D, קפיצה: רווח.")
    game_html = r"""
    <div id="voxel-shell" style="font-family:Arial,sans-serif;color:#17202a;text-align:center">
      <div id="account-panel" style="background:#f3f7fa;border:1px solid #d8e2e8;border-radius:10px;padding:12px;margin:8px 0 12px;text-align:right">
        <strong>👤 חשבון ושמירת עולם</strong>
        <div style="display:flex;gap:7px;flex-wrap:wrap;margin-top:8px">
          <input id="account-email" type="email" placeholder="כתובת מייל" style="padding:9px;border:1px solid #bbc8d0;border-radius:6px;min-width:190px;flex:1">
          <input id="account-password" type="password" placeholder="סיסמה" style="padding:9px;border:1px solid #bbc8d0;border-radius:6px;min-width:150px;flex:1">
          <button id="account-signup">הרשמה</button><button id="account-login">התחברות</button><button id="account-logout" style="display:none">התנתקות</button><button id="account-save" style="background:#267a45;color:white">שמור עולם</button>
        </div>
        <div id="account-status" style="font-size:13px;margin-top:7px;color:#52616b">אפשר לשחק כאורח; התחבר כדי לשמור ולטעון את העולם שלך.</div>
      </div>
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
    <script src="https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2"></script>
    <script src="https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js"></script>
    <script>
    (async()=>{
      const host=document.getElementById('view'),status=document.getElementById('game-status');
      const accountStatus=document.getElementById('account-status');
      accountStatus.textContent='מפעיל את מערכת החשבון והמשחק...';
      window.addEventListener('error',e=>{
        accountStatus.textContent='שגיאת JavaScript: '+(e.message||'שגיאה לא מזוהה');
      });
      window.addEventListener('unhandledrejection',e=>{
        const reason=e.reason;
        accountStatus.textContent='שגיאת הפעלה: '+(reason?.message||String(reason||'שגיאה לא מזוהה'));
      });
      try {
        if(!window.supabase?.createClient){
          await new Promise((resolve,reject)=>{
            const s=document.createElement('script');
            s.src='https://unpkg.com/@supabase/supabase-js@2';
            s.onload=resolve;s.onerror=()=>reject(new Error('לא ניתן לטעון את ספריית Supabase'));
            document.head.appendChild(s);
          });
        }
        if(!window.supabase?.createClient)throw new Error('ספריית Supabase לא זמינה בדפדפן');
      } catch(e) {
        accountStatus.textContent='שגיאה בהפעלת ההתחברות: '+e.message+'. בדוק חיבור לאינטרנט ורענן את העמוד.';
        return;
      }
      const sb=window.supabase.createClient(__SUPABASE_URL__,__SUPABASE_KEY__);
      let currentUser=null,saveTimer=null;
      accountStatus.textContent='המשחק נטען...';
      if(!window.THREE){
        try {
          await new Promise((resolve,reject)=>{
            const s=document.createElement('script');
            s.src='https://unpkg.com/three@0.128.0/build/three.min.js';
            s.onload=resolve;s.onerror=()=>reject(new Error('לא ניתן לטעון את מנוע התלת־ממד'));
            document.head.appendChild(s);
          });
        } catch(e) {
          accountStatus.textContent='המשחק לא הופעל: '+e.message+'. כפתורי החשבון לא יפעלו עד שמנוע המשחק ייטען. בדוק חיבור לאינטרנט ורענן.';
          status.textContent=e.message;
          return;
        }
      }
      if(!window.THREE){status.textContent='מנוע התלת־ממד לא זמין.';accountStatus.textContent='שגיאה: מנוע התלת־ממד לא נטען.';return;}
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
      function showAccount(message){accountStatus.textContent=message;}
      async function saveWorld(){
        if(!currentUser){showAccount('כדי לשמור את העולם, צריך להתחבר לחשבון.');return;}
        const worldData={
          blocks:Array.from(blocks.values()).map(m=>({x:m.userData.x,y:m.userData.y,z:m.userData.z,color:'#'+m.material.color.getHexString()})),
          player:{x:playerX,y:playerY,z:playerZ,yaw,pitch,cameraDistance}
        };
        const {error}=await sb.from('minecraft_worlds').upsert(
          {user_id:currentUser.id,world_data:worldData,updated_at:new Date().toISOString()},
          {onConflict:'user_id'}
        );
        if(error)showAccount('שגיאה בשמירה: '+error.message);
        else showAccount('העולם נשמר בהצלחה ✓');
      }
      function scheduleSave(){
        if(!currentUser)return;
        clearTimeout(saveTimer);
        saveTimer=setTimeout(saveWorld,1200);
      }
      async function loadWorld(){
        const {data,error}=await sb.from('minecraft_worlds').select('world_data').eq('user_id',currentUser.id).maybeSingle();
        if(error){showAccount('לא ניתן לטעון עולם: '+error.message);return;}
        if(!data||!data.world_data){showAccount('ברוך הבא! עדיין אין עולם שמור. הבנייה שלך תישמר אוטומטית.');return;}
        const saved=data.world_data;
        if(Array.isArray(saved.blocks)){
          for(const m of blocks.values())scene.remove(m);
          blocks.clear();
          saved.blocks.forEach(b=>put(b.x,b.y,b.z,b.color));
        }
        if(saved.player){
          playerX=saved.player.x??0;playerY=saved.player.y??.05;playerZ=saved.player.z??7;
          yaw=saved.player.yaw??0;pitch=saved.player.pitch??-.5;
          cameraDistance=saved.player.cameraDistance??5;
          player.position.set(playerX,playerY,playerZ);syncCamera();
        }
        showAccount('העולם השמור נטען בהצלחה ✓');
      }
      function updateAccountUI(){
        document.getElementById('account-logout').style.display=currentUser?'inline-block':'none';
        document.getElementById('account-login').style.display=currentUser?'none':'inline-block';
        document.getElementById('account-signup').style.display=currentUser?'none':'inline-block';
        if(currentUser)showAccount('מחובר בתור '+currentUser.email+' · העולם נשמר אוטומטית');
      }
      document.getElementById('account-signup').onclick=async()=>{
        const email=document.getElementById('account-email').value.trim(),password=document.getElementById('account-password').value;
        if(!email||password.length<6){showAccount('הזן כתובת מייל וסיסמה באורך 6 תווים לפחות.');return;}
        const {data,error}=await sb.auth.signUp({email,password});
        if(error)showAccount('שגיאה בהרשמה: '+error.message);
        else if(data.session){currentUser=data.user;updateAccountUI();await loadWorld();}
        else showAccount('נשלח אליך מייל לאישור ההרשמה. אשר אותו ואז התחבר.');
      };
      document.getElementById('account-login').onclick=async()=>{
        const email=document.getElementById('account-email').value.trim(),password=document.getElementById('account-password').value;
        const {data,error}=await sb.auth.signInWithPassword({email,password});
        if(error)showAccount('שגיאה בהתחברות: '+error.message);
        else{currentUser=data.user;updateAccountUI();await loadWorld();}
      };
      document.getElementById('account-logout').onclick=async()=>{
        await saveWorld();await sb.auth.signOut();currentUser=null;updateAccountUI();showAccount('התנתקת מהחשבון.');
      };
      document.getElementById('account-save').onclick=saveWorld;
      sb.auth.onAuthStateChange((_event,session)=>{
        currentUser=session?.user||null;updateAccountUI();
        if(currentUser)setTimeout(()=>loadWorld().catch(e=>showAccount('שגיאה בטעינת העולם: '+e.message)),0);
      });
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
      let yaw=0,pitch=-.5,cameraDistance=7;const keys={};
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
        if(h){const p=h.object.position.clone().add(h.face.normal);put(Math.round(p.x),Math.round(p.y),Math.round(p.z),selected);status.textContent='הבלוק נוסף!';scheduleSave();}
        else {const dir=new THREE.Vector3(-Math.sin(yaw),0,-Math.cos(yaw));const x=Math.round(camera.position.x+dir.x*3),z=Math.round(camera.position.z+dir.z*3);put(x,1,z,selected);status.textContent='הבלוק נוסף מולך!';scheduleSave();}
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
          status.textContent='הבלוק נוצר במקום שעליו לחצת!';scheduleSave();
          return;
        }
        // If the click points at empty space, place the block on the ground plane at that screen position.
        const ground=new THREE.Plane(new THREE.Vector3(0,1,0),-.5);
        const point=new THREE.Vector3();
        if(ray.ray.intersectPlane(ground,point) && Math.abs(point.x)<=9.5 && Math.abs(point.z)<=9.5){
          put(Math.round(point.x),1,Math.round(point.z),selected);
          status.textContent='הבלוק נוצר במקום שעליו לחצת!';scheduleSave();
        }else{
          status.textContent='אין משטח פנוי במקום הזה. לחץ על הקרקע או על צד של בלוק.';
        }
      }
      function removeTarget(){const h=target();if(!h){status.textContent='כוון למרכז בלוק קרוב כדי להסיר אותו.';return;}remove(h.object);status.textContent='הבלוק הוסר.';scheduleSave();}
      document.getElementById('add-block').onclick=placeBlock;
      document.getElementById('remove-block').onclick=removeTarget;

      document.querySelectorAll('#voxel-game .move').forEach(b=>{
        const code=b.dataset.key;
        const start=e=>{e.preventDefault();keys[code]=true;};
        const stop=e=>{e.preventDefault();keys[code]=false;};
        b.addEventListener('pointerdown',start);b.addEventListener('pointerup',stop);
        b.addEventListener('pointerleave',stop);b.addEventListener('pointercancel',stop);
      });
      document.getElementById('reset-world').onclick=()=>{clearWorld();playerX=0;playerZ=7;playerY=.05;vy=0;onGround=true;yaw=0;pitch=-.5;cameraDistance=7;player.position.set(playerX,playerY,playerZ);syncCamera();status.textContent='העולם נבנה מחדש.';scheduleSave();};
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
    })().catch(e=>{
      const el=document.getElementById('account-status');
      if(el)el.textContent='המשחק נעצר בגלל שגיאה: '+(e?.message||String(e));
      const gs=document.getElementById('game-status');
      if(gs)gs.textContent='שגיאת הפעלה. רענן את העמוד.';
    });
    </script>
    """
    supabase_url = st.secrets.get("SUPABASE_URL", "")
    supabase_key = st.secrets.get("SUPABASE_KEY", "")
    if not supabase_url or not supabase_key:
        st.error("חסרים SUPABASE_URL או SUPABASE_KEY ב־Streamlit Secrets.")
    game_html = game_html.replace("__SUPABASE_URL__", json.dumps(supabase_url))
    game_html = game_html.replace("__SUPABASE_KEY__", json.dumps(supabase_key))
    components.html(game_html, height=760, scrolling=False)

render_build_game()

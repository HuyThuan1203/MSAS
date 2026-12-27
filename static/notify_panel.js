/* Feedback 5, section N: alert channels (Telegram, Gmail, Zalo) of the server. Self-contained: own strings (EN / VI), own dialog, one link
 * appended to the Settings drawer. It talks only to /api/notify/* of this server. Secrets are never typed, shown or stored here: they are
 * environment variables of the server (docs/notify/SETUP_CHANNELS_VI.md). Every server text is written with textContent. */
(function(){
'use strict';
if(/[?&]pane=2(&|$)/.test(location.search))return;            // chart 2 follows the host page
const S={
 en:{title:'Notifications',open:'Notifications (Telegram, Gmail, Zalo)…',close:'Close',refresh:'Refresh',
  intro:'Alerts are sent by the MSAS server, also when no browser is open. Tokens and passwords are set as environment variables on the server computer, never here.',
  offline:'This is the single-file offline version. It cannot send alerts. Use the MSAS server version (python run.py).',
  desktop:'The desktop app does not send alerts. Use the MSAS server version (python run.py) on a computer that stays on.',
  not_in_build:'This server build has no alert module. Use the MSAS server version (python run.py).',
  off:'Alerts are switched off. Set notifications.enabled = true in msas.config.json, switch on at least one channel, then restart MSAS.',
  realtime_off:'Live data is off, so there is nothing to alert about. Set realtime.enabled = true in msas.config.json and restart MSAS.',
  not_started:'Alerts did not start. Look at the server window for the reason.',
  noServer:'The server does not answer.',auth:'Sign-in needed: open MSAS with your access link again.',guide:'Step-by-step guide: docs/notify/SETUP_CHANNELS_VI.md',
  running:'Alerts are running.',telegram:'Telegram',email:'Gmail / e-mail',zalo:'Zalo',
  stReady:'Ready',stOff:'Off in msas.config.json',stSecret:'Secret missing on the server',stHeld:'On hold',
  hold_auth:'The token or App Password was refused. Create a new one, set the environment variable and restart MSAS.',
  hold_quota:'The sending limit of the account is used up. Waiting alerts go out later or expire.',
  hold_unreachable:'The service cannot be reached. MSAS tries again by itself.',
  retryAt:'Next try: {t}',lastOk:'Last success: {t}',never:'never',lastErr:'Last error: {e}',pollErr:'Reading the bot failed: {e}',
  counts:'Waiting {p} · Unclear {u} · Not delivered {d}',
  linkBot:'Create linking code',linkMail:'Send code',confirm:'Confirm',address:'E-mail address',code:'Code from the mail',
  codeShown:'Send this message to your bot within 10 minutes:',mailSent:'A code was sent to {a}. Enter it below within 10 minutes.',linked:'Linked.',
  dests:'Linked destinations',noDest:'Nothing is linked yet. Link a channel above.',paused:'Paused',active:'Active',
  test:'Send test',pause:'Pause',resume:'Resume',unlink:'Unlink',unlinkAsk:'Unlink {a}? It will get no more alerts.',testOk:'Test sent. Look at your phone or inbox.',
  kinds:'Alerts',lang:'Language',quiet:'Quiet hours',from:'From',to:'To',quietNote:'In this computer\'s time (UTC{o}). Low-priority alerts are dropped, the others are sent when quiet hours end.',
  watch:'Watchlist',watchNote:'One series per line: provider symbol timeframe, for example: binance BTCUSDT M15. Empty = the series MSAS starts automatically.',
  save:'Save',saved:'Saved.',badLine:'Line {n}: write provider, symbol and timeframe.',needKind:'Choose at least one alert.',
  unclear:'Unclear deliveries',unclearNote:'No answer came back, so MSAS does not know whether these arrived. Look at the chat first.',arrived:'It arrived',again:'Send again',drop:'Discard',
  series:'Watched without a browser: {s}',none:'none',problems:'Needs attention',
  k_mss_reversal:'S+ (Main reversal)',k_main_trend_flip:'Main trend flip without S+',k_cisd_wick:'C (wick attempt)',k_cisd_delivery:'B (CISD)',k_major_levels:'Major High / Low moved',k_feed_status:'Data feed status',
  e_SLOW_DOWN:'Too many tries. Wait a moment.',e_BAD_CODE:'The code is wrong or expired.',e_BAD_ADDRESS:'This is not a valid e-mail address.',e_NOT_ALLOWED:'This address is not in address_allowlist of msas.config.json.',
  e_POLL_OFF:'poll_commands is false in msas.config.json, so MSAS cannot read the code.',e_blocked:'The user blocked the bot or never wrote to it.',e_uncertain:'No answer came back. Look at the chat before you try again.',
  p_MAX_SUBSCRIPTIONS:'{s}: too many live series. Raise realtime.max_subscriptions or shorten the list.',p_NOT_AVAILABLE:'{s}: cannot be watched ({e}).',
  p_WILDCARD_WITHOUT_SERIES:'{s}: matches no series that runs by itself. Name provider, symbol and timeframe.',p_NO_SERIES:'No series runs without a browser. Fill realtime.autostart or a watchlist.',
  p_ENGINE_OFF:'The structure engine is not running on the server (is Node.js installed?). No alerts are produced.'},
 vi:{title:'Thông báo',open:'Thông báo (Telegram, Gmail, Zalo)…',close:'Đóng',refresh:'Làm mới',
  intro:'Máy chủ MSAS gửi cảnh báo, kể cả khi không mở trình duyệt. Token và mật khẩu được đặt bằng biến môi trường trên máy chạy MSAS, không nhập ở đây.',
  offline:'Đây là bản ngoại tuyến một tệp, không gửi được cảnh báo. Hãy dùng bản máy chủ MSAS (python run.py).',
  desktop:'Ứng dụng desktop không gửi cảnh báo. Hãy dùng bản máy chủ MSAS (python run.py) trên một máy luôn bật.',
  not_in_build:'Bản máy chủ này không có phần gửi cảnh báo. Hãy dùng bản máy chủ MSAS (python run.py).',
  off:'Cảnh báo đang tắt. Đặt notifications.enabled = true trong msas.config.json, bật ít nhất một kênh rồi khởi động lại MSAS.',
  realtime_off:'Dữ liệu trực tiếp đang tắt nên không có gì để báo. Đặt realtime.enabled = true trong msas.config.json rồi khởi động lại MSAS.',
  not_started:'Phần cảnh báo chưa chạy được. Xem lý do ở cửa sổ máy chủ.',
  noServer:'Máy chủ không trả lời.',auth:'Cần đăng nhập: hãy mở lại MSAS bằng liên kết truy cập của bạn.',guide:'Hướng dẫn từng bước: docs/notify/SETUP_CHANNELS_VI.md',
  running:'Cảnh báo đang chạy.',telegram:'Telegram',email:'Gmail / email',zalo:'Zalo',
  stReady:'Sẵn sàng',stOff:'Đang tắt trong msas.config.json',stSecret:'Máy chủ chưa có token / mật khẩu',stHeld:'Tạm giữ',
  hold_auth:'Token hoặc Mật khẩu ứng dụng bị từ chối. Hãy tạo mới, đặt lại biến môi trường và khởi động lại MSAS.',
  hold_quota:'Tài khoản đã hết hạn mức gửi. Tin đang chờ sẽ được gửi sau hoặc hết hạn.',
  hold_unreachable:'Không kết nối được dịch vụ. MSAS sẽ tự thử lại.',
  retryAt:'Thử lại lúc: {t}',lastOk:'Gửi thành công gần nhất: {t}',never:'chưa có',lastErr:'Lỗi gần nhất: {e}',pollErr:'Không đọc được tin gửi cho bot: {e}',
  counts:'Đang chờ {p} · Chưa rõ {u} · Không gửi được {d}',
  linkBot:'Tạo mã liên kết',linkMail:'Gửi mã',confirm:'Xác nhận',address:'Địa chỉ email',code:'Mã trong thư',
  codeShown:'Gửi tin nhắn này cho bot của bạn trong vòng 10 phút:',mailSent:'Đã gửi mã tới {a}. Nhập mã bên dưới trong vòng 10 phút.',linked:'Đã liên kết.',
  dests:'Nơi nhận đã liên kết',noDest:'Chưa liên kết nơi nhận nào. Hãy liên kết một kênh ở trên.',paused:'Tạm dừng',active:'Đang bật',
  test:'Gửi thử',pause:'Tạm dừng',resume:'Bật lại',unlink:'Hủy liên kết',unlinkAsk:'Hủy liên kết {a}? Nơi này sẽ không nhận cảnh báo nữa.',testOk:'Đã gửi tin thử. Hãy xem điện thoại hoặc hộp thư.',
  kinds:'Loại cảnh báo',lang:'Ngôn ngữ',quiet:'Giờ yên lặng',from:'Từ',to:'Đến',quietNote:'Theo giờ máy này (UTC{o}). Tin ưu tiên thấp bị bỏ, các tin khác được gửi khi hết giờ yên lặng.',
  watch:'Danh sách theo dõi',watchNote:'Mỗi dòng một chuỗi: sàn, mã, khung thời gian, ví dụ: binance BTCUSDT M15. Để trống = các chuỗi MSAS tự khởi động.',
  save:'Lưu',saved:'Đã lưu.',badLine:'Dòng {n}: cần ghi đủ sàn, mã và khung thời gian.',needKind:'Hãy chọn ít nhất một loại cảnh báo.',
  unclear:'Tin chưa rõ đã tới hay chưa',unclearNote:'Dịch vụ không trả lời nên MSAS không biết tin đã tới chưa. Hãy xem khung chat trước.',arrived:'Đã nhận được',again:'Gửi lại',drop:'Bỏ',
  series:'Theo dõi khi không mở trình duyệt: {s}',none:'không có',problems:'Cần xử lý',
  k_mss_reversal:'S+ (đảo chiều Main)',k_main_trend_flip:'Main đổi chiều không có S+',k_cisd_wick:'C (râu nến vượt mức)',k_cisd_delivery:'B (CISD)',k_major_levels:'Major High / Low thay đổi',k_feed_status:'Trạng thái nguồn dữ liệu',
  e_SLOW_DOWN:'Thử quá nhiều lần. Hãy chờ một chút.',e_BAD_CODE:'Mã sai hoặc đã hết hạn.',e_BAD_ADDRESS:'Địa chỉ email không hợp lệ.',e_NOT_ALLOWED:'Địa chỉ này không có trong address_allowlist của msas.config.json.',
  e_POLL_OFF:'poll_commands đang là false trong msas.config.json nên MSAS không đọc được mã.',e_blocked:'Người dùng đã chặn bot hoặc chưa từng nhắn cho bot.',e_uncertain:'Dịch vụ không trả lời. Hãy xem khung chat trước khi thử lại.',
  p_MAX_SUBSCRIPTIONS:'{s}: quá nhiều chuỗi trực tiếp. Tăng realtime.max_subscriptions hoặc rút ngắn danh sách.',p_NOT_AVAILABLE:'{s}: không theo dõi được ({e}).',
  p_WILDCARD_WITHOUT_SERIES:'{s}: không khớp chuỗi nào đang tự chạy. Hãy ghi rõ sàn, mã và khung thời gian.',p_NO_SERIES:'Không có chuỗi nào chạy khi không mở trình duyệt. Hãy điền realtime.autostart hoặc danh sách theo dõi.',
  p_ENGINE_OFF:'Bộ phân tích cấu trúc không chạy trên máy chủ (đã cài Node.js chưa?). Sẽ không có cảnh báo nào.'}
};
const lang=()=>document.documentElement.lang==='vi'?'vi':'en';
const t=(k,p={})=>(S[lang()][k]??k).replace(/\{(\w+)\}/g,(m,n)=>p[n]??'');
const has=k=>k in S.en;
function el(tag,props={},...kids){const e=document.createElement(tag);for(const [k,v] of Object.entries(props))k==='data'?Object.assign(e.dataset,v):k in e?e[k]=v:e.setAttribute(k,v);e.append(...kids.filter(x=>x!=null&&x!==''));return e;}
const note=(text,cls='')=>el('p',{className:'set-note '+cls,textContent:text});
const button=(label,fn,id)=>{const b=el('button',{type:'button',className:'upload-btn',textContent:label});if(id)b.id=id;b.addEventListener('click',()=>run(b,fn));return b;};
const when=ms=>ms?new Date(ms).toLocaleString(lang()==='vi'?'vi-VN':'en-GB'):t('never');
const errText=r=>has('e_'+(r.code||r.kind))?t('e_'+(r.code||r.kind)):r.reason&&has('hold_'+r.reason)?t('hold_'+r.reason):r.error||r.detail||r.code||r.kind||'?';

let dialog,body,msg,state=null,linking=null,timer=0,drawn='';    // linking: {channel, code | address}
const dirty=()=>!!body.querySelector('[data-dirty="1"]')||(body.contains(document.activeElement)&&document.activeElement.matches('input,select,textarea'));
async function call(action,payload){
 try{
  const r=await fetch('/api/notify/'+action,payload?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)}:{cache:'no-store'});
  const j=await r.json().catch(()=>({}));
  if(r.status===401)return {ok:false,error:t('auth')};
  return r.ok?{ok:true,...j}:{...j,ok:false};
 }catch(_){return {ok:false,error:t('noServer')};}
}
function say(text,bad=false){msg.textContent=text;msg.dataset.bad=bad?'1':'0';}
async function run(b,fn){b.disabled=true;try{await fn();}finally{b.disabled=false;}}
async function act(action,payload,okText){
 const r=await call(action,payload);say(r.ok?okText||'':errText(r),!r.ok);
 if(r.ok)await load(true);
 return r;
}
async function load(force=false){
 if(window.MSASOfflineAPI){state={available:false,reason:'offline'};return draw(force);}
 const r=await call('status'),before=new Set((state?.destinations||[]).map(d=>d.id));
 state=r.ok?r:{available:false,error:r.error};
 if(linking&&r.ok&&r.destinations.some(d=>!before.has(d.id)&&d.channel===linking.channel)){linking=null;say(t('linked'));force=true;}
 draw(force);
}
function draw(force=false){
 const sig=lang()+JSON.stringify([state,linking]);
 if(!force&&(sig===drawn||dirty()))return;                      // never throw away what the user is typing
 drawn=sig;body.replaceChildren();
 dialog.querySelector('h2').textContent=t('title');
 dialog.querySelector('#notifyClose').setAttribute('aria-label',t('close'));dialog.querySelector('#notifyDone').textContent=t('close');dialog.querySelector('#notifyRefresh').textContent=t('refresh');
 if(!state)return;
 if(state.available===false){body.append(note(state.error||t(state.reason||'noServer')));return;}
 body.append(note(t('intro')),note(state.running?t('running'):t(state.reason||'not_started'),state.running?'':'nt-bad'));
 const probs=state.problems||[];
 if(probs.length)body.append(group('problems',true,...probs.map(p=>note(has('p_'+p.code)?t('p_'+p.code,{s:p.series,e:p.error}):p.series+': '+p.error,'nt-bad'))));
 for(const name of ['telegram','email','zalo'])body.append(channel(name,state.channels[name]));
 if(state.running){
  body.append(group('dests',true,...(state.destinations.length?state.destinations.map(destination):[note(t('noDest'))])));
  if(state.uncertain.length)body.append(group('unclear',true,note(t('unclearNote')),...state.uncertain.map(unclear)));
  body.append(note(t('series',{s:state.series.join(', ')||t('none')})));
 }
 body.append(note(t('guide')));
}
function group(key,open,...kids){return el('details',{className:'set-group',open,data:{part:key}},el('summary',{textContent:t(key)}),...kids);}
function channel(name,c){
 const st=!c.enabled?'stOff':!c.configured?'stSecret':c.held?'stHeld':'stReady',g=group(name,c.enabled||linking?.channel===name);
 g.dataset.channel=name;g.dataset.state=st;g.querySelector('summary').textContent=t(name)+' · '+t(st);
 if(c.enabled&&c.problem)g.append(note(c.problem,'nt-bad'));
 if(c.held)g.append(note(t('hold_'+c.hold_reason)+' '+t('retryAt',{t:when(c.hold_until_ms)}),'nt-bad'));
 if(!state.running)return g;
 g.append(note(t('counts',{p:c.pending,u:c.uncertain,d:c.dead})),note(t('lastOk',{t:when(c.last_success_ms)})));
 if(c.last_error)g.append(note(t('lastErr',{e:c.last_error})));
 if(c.poll_error)g.append(note(t('pollErr',{e:c.poll_error}),'nt-bad'));
 if(!c.running)return g;
 g.addEventListener('input',()=>{g.dataset.dirty='1';});
 if(name!=='email'){
  g.append(button(t('linkBot'),async()=>{const r=await call('pair',{channel:name});if(r.ok){linking={channel:name,code:r.code};say('');draw(true);}else say(errText(r),true);},'link_'+name));
  if(linking?.channel===name)g.append(note(t('codeShown')),el('p',{className:'mono nt-code',id:'notifyCode',textContent:'/start '+linking.code}));
  return g;
 }
 const addr=el('input',{type:'email',id:'notifyAddress',autocomplete:'email',maxLength:254});
 g.append(el('label',{className:'set-row nt-field'},t('address'),addr),button(t('linkMail'),async()=>{
  const r=await call('pair',{channel:'email',address:addr.value});
  if(r.ok){linking={channel:'email',address:addr.value,shown:r.address};say('');draw(true);body.querySelector('#notifyMailCode')?.focus();}else say(errText(r),true);
 },'link_email'));
 if(linking?.channel==='email'){
  addr.value=linking.address;
  const code=el('input',{type:'text',id:'notifyMailCode',autocomplete:'one-time-code',maxLength:12});
  g.append(note(t('mailSent',{a:linking.shown})),el('label',{className:'set-row nt-field'},t('code'),code),button(t('confirm'),async()=>{
   const r=await call('pair/confirm',{address:linking.address,code:code.value});
   if(r.ok){linking=null;await load(true);say(t('linked'));}else say(errText(r),true);
  },'confirm_email'));
 }
 return g;
}
const offset=()=>-new Date().getTimezoneOffset();
const offsetText=m=>(m<0?'-':'+')+String(Math.floor(Math.abs(m)/60)).padStart(2,'0')+':'+String(Math.abs(m)%60).padStart(2,'0');
function parseWatch(text){
 const out=[];
 text.split('\n').forEach((line,i)=>{
  const p=line.trim().split(/[\s,;/|]+/).filter(Boolean);if(!p.length)return;
  if(p.length!==3)throw Error(t('badLine',{n:i+1}));
  out.push({provider:p[0].toLowerCase(),symbol:p[1].toUpperCase(),timeframe:p[2].toUpperCase()});
 });
 return out;
}
function destination(d){
 const r=d.rules,box=el('fieldset',{className:'set-struct nt-dest',data:{id:d.id}});
 const send=(action,extra,okText)=>act('destination',{id:d.id,action,...extra},okText);
 box.append(el('legend',{textContent:`${t(d.channel)} · ${d.address} · ${t(d.paused?'paused':'active')}`}),
  el('div',{className:'nt-actions'},
   button(t('test'),async()=>{const x=await call('test',{id:d.id});say(x.ok?t('testOk'):errText(x),!x.ok);load();}),
   button(t(d.paused?'resume':'pause'),()=>send(d.paused?'resume':'pause')),
   button(t('unlink'),()=>window.confirm(t('unlinkAsk',{a:d.address}))?send('unlink'):null)));
 const kinds=state.kinds.map(k=>el('input',{type:'checkbox',value:k,checked:r.kinds.includes(k)}));
 const language=el('select',{},el('option',{value:'en',textContent:'EN'}),el('option',{value:'vi',textContent:'VI'}));language.value=r.language;
 const quiet=el('input',{type:'checkbox',checked:!!r.quiet_hours}),from=el('input',{type:'time',value:r.quiet_hours?.start||'22:00'}),to=el('input',{type:'time',value:r.quiet_hours?.end||'07:00'});
 const zone=r.quiet_hours?r.quiet_hours.utc_offset_minutes??0:offset();
 const watch=el('textarea',{rows:3,spellcheck:false,value:r.watchlist.map(w=>[w.provider||'*',w.symbol||'*',w.timeframe||'*'].join(' ')).join('\n')});
 const row=(label,input)=>el('label',{className:'set-row nt-field'},label,input);
 box.append(note(t('kinds')),...kinds.map(i=>row(t('k_'+i.value),i)),row(t('lang'),language),
  row(t('quiet'),quiet),row(t('from'),from),row(t('to'),to),note(t('quietNote',{o:offsetText(zone)})),
  el('label',{className:'nt-watch'},t('watch'),watch),note(t('watchNote')),
  button(t('save'),async()=>{
   const chosen=kinds.filter(i=>i.checked).map(i=>i.value);if(!chosen.length)return say(t('needKind'),true);
   let list;try{list=parseWatch(watch.value);}catch(e){return say(e.message,true);}
   box.dataset.dirty='0';
   const x=await send('rules',{rules:{kinds:chosen,language:language.value,watchlist:list,
    quiet_hours:quiet.checked?{...(r.quiet_hours||{}),utc_offset_minutes:zone,start:from.value,end:to.value}:null}},t('saved'));
   if(!x.ok)box.dataset.dirty='1';
  }));
 box.addEventListener('input',()=>{box.dataset.dirty='1';});
 return box;
}
function unclear(u){
 const go=action=>()=>act('uncertain',{id:u.id,action});
 return el('div',{className:'nt-unclear'},note(`${t(u.channel)} ${u.address}: ${u.text}`),el('div',{className:'nt-actions'},button(t('arrived'),go('sent')),button(t('again'),go('resend')),button(t('drop'),go('dead'))));
}
function build(){
 document.head.append(el('style',{textContent:
  '#notifyDialog .set-note{margin-top:0;margin-bottom:0}.nt-bad{color:#ffb4a8!important}.nt-actions{display:flex;gap:8px;flex-wrap:wrap;margin:6px 0}.nt-field input:not([type=checkbox]),.nt-watch textarea{background:#132530;border:1px solid #324b59;border-radius:7px;color:#ddebf0;padding:4px 8px;font:inherit;min-width:0}'
  +'.nt-watch{display:grid;gap:4px;font-size:12px}.nt-code{font-size:18px;user-select:all;color:#9df5dd}#notifyMsg{min-height:18px;padding:0 18px;margin:0;font-size:12px;color:#9df5dd}#notifyMsg[data-bad="1"]{color:#ffb4a8}#notifyDialog .upload-btn{min-height:28px}#notifyDialog .upload-btn:disabled{opacity:.5}'}));
 body=el('div',{className:'set-body'});msg=el('p',{id:'notifyMsg',role:'status','aria-live':'polite'});
 const button2=(id,cls,fn)=>{const b=el('button',{type:'button',id,className:cls});b.addEventListener('click',fn);return b;};
 const x=button2('notifyClose','delete-btn',()=>dialog.close());x.textContent='×';
 dialog=el('dialog',{id:'notifyDialog',className:'settings-drawer','aria-labelledby':'notifyTitle'},
  el('div',{className:'set-head'},el('h2',{id:'notifyTitle'}),x),msg,body,
  el('div',{className:'set-foot'},button2('notifyRefresh','upload-btn',()=>load(true)),button2('notifyDone','modal-primary',()=>dialog.close())));
 dialog.addEventListener('click',e=>{if(e.target===dialog)dialog.close();});
 dialog.addEventListener('close',()=>{clearInterval(timer);linking=null;document.getElementById('openSettings')?.focus();});
 document.body.append(dialog);
}
function open(){
 if(!dialog)build();
 if(dialog.open)return;
 window.MSASSettings?.close();say('');state=null;draw(true);dialog.showModal();load(true);
 clearInterval(timer);timer=setInterval(()=>{if(!document.hidden)load();},4000);
}
// The one link in Settings. Its text follows the page language.
const host=document.querySelector('#settingsDialog .set-body');
if(host){
 const link=el('button',{type:'button',id:'openNotify',className:'upload-btn'});link.style.margin='8px 0';link.style.minHeight='32px';
 const label=()=>{link.textContent=t('open');if(dialog?.open)draw();};
 link.addEventListener('click',open);host.append(link);label();
 new MutationObserver(label).observe(document.documentElement,{attributes:true,attributeFilter:['lang']});
}
window.MSASNotifyPanel={open,strings:S,parseWatch};
})();

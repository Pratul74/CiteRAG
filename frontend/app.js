const state = { conversationId: null, documentIds: [], file: null, uploadGeneration: 0, token: null, authMode: 'login' };
const $ = (id) => document.getElementById(id);
const api = async (path, options = {}) => {
  const headers = new Headers(options.headers || {});
  if (state.token) headers.set('Authorization', `Bearer ${state.token}`);
  const response = await fetch(path, { ...options, headers });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = data.detail;
    throw new Error((detail && typeof detail === 'object' ? detail.message : detail) || 'Something went wrong');
  }
  return data;
};
function toast(message) { const el=$('toast'); el.textContent=message; el.classList.add('show'); setTimeout(()=>el.classList.remove('show'),3200); }
function textNode(tag, className, text) { const node=document.createElement(tag); if(className) node.className=className; node.textContent=String(text ?? ''); return node; }
function addMessage(role, content, citations=[], structured=null) {
  $('welcome').style.display='none';
  const row=document.createElement('div'); row.className=`message ${role}`;
  row.append(textNode('div','avatar',role==='assistant'?'✦':'You'));
  const bubble=document.createElement('div'); bubble.className='bubble';
  if(role==='assistant' && structured) {
    if(!structured.found) bubble.append(textNode('div','not-found',content || "I couldn't find the answer in the uploaded document."));
    else {
      bubble.append(textNode('div','answer-summary',structured.summary));
      const list=document.createElement('div'); list.className='answer-points';
      (structured.points||[]).forEach((point,index)=>{
        const card=document.createElement('article'); card.className='answer-point';
        const badge=textNode('span','point-number',index+1); badge.setAttribute('aria-hidden','true');
        const body=document.createElement('div'); body.className='point-body';
        body.append(textNode('h3','',point.heading),textNode('p','',point.detail));
        const chips=document.createElement('div'); chips.className='source-chips';
        (point.source_ids||[]).forEach(sourceId=>{
          const citation=citations.find(c=>c.source_id===sourceId); if(!citation) return;
          const label=[citation.citation,citation.page_number ? `p.${citation.page_number}` : ''].filter(Boolean).join(' · ');
          const chip=textNode('button','source-chip',`⌁ ${label}`); chip.type='button'; chip.setAttribute('aria-label',`Show source ${label}`);
          chip.onclick=()=>{ const target=bubble.querySelector(`[data-source-id="${sourceId}"]`); if(target){target.open=true;target.scrollIntoView({behavior:'smooth',block:'nearest'});} };
          chips.append(chip);
        });
        body.append(chips); card.append(badge,body); list.append(card);
      });
      bubble.append(list);
    }
    const unique=citations.filter((c,i,a)=>a.findIndex(x=>x.source_id===c.source_id)===i);
    if(unique.length){
      const details=document.createElement('details'); details.className='sources'; details.append(textNode('summary','','Sources'));
      unique.forEach(c=>{ const item=document.createElement('article'); item.className='source-item'; item.dataset.sourceId=c.source_id;
        item.append(textNode('div','source-title',`${c.citation}${c.page_number?` · p.${c.page_number}`:''}`),textNode('blockquote','',c.content)); details.append(item); });
      bubble.append(details);
    }
  } else bubble.append(textNode('div','plain-answer',content));
  row.append(bubble); $('messages').append(row); $('chat').scrollTop=$('chat').scrollHeight;
}
async function loadHistory() { try { const chats=await api('/api/v1/conversations'); const history=$('history'); history.replaceChildren(); if(!chats.length) history.append(textNode('div','empty-history','No conversations yet')); chats.forEach(c=>{const b=textNode('button','history-item',c.title);b.dataset.id=c.id;b.onclick=()=>openConversation(b.dataset.id);history.append(b);}); } catch(e) { toast(e.message); } }
async function openConversation(id) { try { const chat=await api(`/api/v1/conversations/${id}`); state.conversationId=chat.id; state.documentIds=chat.document_ids||[]; $('messages').replaceChildren(); $('welcome').style.display='none'; chat.messages.forEach(m=>addMessage(m.role,m.content,m.citations||[],m.structured||null)); document.querySelectorAll('.history-item').forEach(b=>b.classList.toggle('active',b.dataset.id===id)); } catch(e){toast(e.message);} }

function newChat() { state.conversationId=null; state.documentIds=[]; $('messages').replaceChildren(); $('welcome').style.display='block'; document.querySelectorAll('.history-item').forEach(b=>b.classList.remove('active')); }


async function waitForDocument(result, pill, generation) {
  let delay = 1000;
  while (generation === state.uploadGeneration) {
    try {
      const status = await api(result.status_url);
      if (generation !== state.uploadGeneration) return;
      if (status.status === 'ready') {
        const wrap = textNode('div','file-pill',`✓ ${status.filename} `);
        const remove = textNode('button','','×');
        remove.type = 'button';
        remove.setAttribute('aria-label','Remove document');
        remove.onclick = () => { state.uploadGeneration++; state.file=null; state.documentIds=[]; pill.replaceChildren(); };
        wrap.append(remove); pill.replaceChildren(wrap); toast('Document ready to chat'); return;
      }
      if (status.status === 'failed') {
        state.documentIds = [];
        pill.replaceChildren();
        toast(status.error_reason || 'Document processing failed.');
        return;
      }
      pill.replaceChildren(textNode('div','file-pill',`${status.filename} — ${status.status}…`));
    } catch (error) {
      if (generation !== state.uploadGeneration) return;
      pill.replaceChildren(); toast(error.message); return;
    }
    await new Promise(resolve => setTimeout(resolve, delay));
    delay = Math.min(Math.round(delay * 1.5), 8000);
  }
}

async function upload(file) {
  const pill=$('attached'); const generation=++state.uploadGeneration;
  pill.replaceChildren(textNode('div','file-pill',`${file.name} — uploading…`));
  const form=new FormData(); form.append('file',file);
  try {
    const result=await api('/api/v1/documents/upload',{method:'POST',body:form});
    if(generation!==state.uploadGeneration) return;
    state.documentIds=[result.document_id];
    await waitForDocument(result,pill,generation);
  } catch(e) { if(generation===state.uploadGeneration){pill.replaceChildren();toast(e.message);} }
}


async function ask(question) { const send=$('send-button'); send.disabled=true; addMessage('user',question); const thinking=document.createElement('div'); thinking.className='message assistant loading'; thinking.append(textNode('div','avatar','✦'),textNode('div','bubble','Thinking…')); $('messages').append(thinking); try { const result=await api('/api/v1/chat/ask',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({question,top_k:5,document_ids:state.documentIds.length?state.documentIds:null,conversation_id:state.conversationId,idempotency_key:crypto.randomUUID()})}); state.conversationId=result.conversation_id; thinking.remove(); addMessage('assistant',result.answer,result.citations||[],{found:result.found,summary:result.summary,points:result.points}); await loadHistory(); } catch(e){thinking.remove();addMessage('assistant',`I couldn't complete that request: ${e.message}`);} finally {send.disabled=false;} }


$('composer').onsubmit=(e)=>{e.preventDefault();const input=$('question');const value=input.value.trim();if(value&&!$('send-button').disabled){input.value='';input.style.height='auto';ask(value);}};
$('question').oninput=(e)=>{e.target.style.height='auto';e.target.style.height=Math.min(e.target.scrollHeight,120)+'px';};
$('attach-button').onclick=()=>$('file-input').click(); $('file-input').onchange=(e)=>{if(e.target.files[0]){state.file=e.target.files[0];upload(state.file);}};
$('new-chat').onclick=newChat; $('menu-button').onclick=()=>$('sidebar').classList.toggle('open'); document.querySelectorAll('[data-suggestion]').forEach(b=>b.onclick=()=>{ $('question').value=b.dataset.suggestion; $('question').focus(); }); loadHistory();
$('auth-button').onclick=async()=>{ if(state.token){try{await api('/api/v1/auth/logout',{method:'POST'});}catch(_){}state.token=null;state.conversationId=null;state.documentIds=[];$('messages').replaceChildren();$('history').replaceChildren();$('welcome').style.display='block';$('auth-button').textContent='Sign in';toast('Signed out');return;} $('auth-message').textContent='';$('auth-dialog').showModal();$('auth-username').focus();};
function setAuthMode(mode){state.authMode=mode;const registering=mode==='register';$('auth-title').textContent=registering?'Create your CiteRAG account':'Sign in to CiteRAG';$('auth-submit').textContent=registering?'Create account':'Sign in';$('auth-password').autocomplete=registering?'new-password':'current-password';$('auth-mode-login').setAttribute('aria-pressed',String(!registering));$('auth-mode-register').setAttribute('aria-pressed',String(registering));$('auth-message').textContent=registering?'Choose a username and a password with at least 12 characters.':'';}
$('auth-mode-login').onclick=()=>setAuthMode('login');$('auth-mode-register').onclick=()=>setAuthMode('register');$('auth-close').onclick=()=>$('auth-dialog').close();
$('auth-form').onsubmit=async(event)=>{event.preventDefault();const submit=$('auth-submit');submit.disabled=true;$('auth-message').textContent='';const username=$('auth-username').value.trim();const password=$('auth-password').value;try{const result=await api(`/api/v1/auth/${state.authMode}`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username,password})});state.token=result.access_token;$('auth-dialog').close();$('auth-form').reset();$('auth-button').textContent='Sign out';await loadHistory();toast(state.authMode==='register'?'Account created':'Signed in');}catch(error){$('auth-message').textContent=error.message;}finally{submit.disabled=false;}};
$('auth-token').onclick=async()=>{const token=window.prompt('Paste your configured bearer access token. It remains in memory until sign out or reload.');if(!token)return;state.token=token.trim();try{await api('/api/v1/conversations');$('auth-dialog').close();$('auth-button').textContent='Sign out';await loadHistory();}catch(error){state.token=null;$('auth-message').textContent=error.message;}};

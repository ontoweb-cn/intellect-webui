// ═══════════════════════════════════════════════════════════════════════════════
// Intellect Web UI — First-run onboarding wizard
// ═══════════════════════════════════════════════════════════════════════════════

/** Safe i18n helper — guards against `t` not being defined when i18n.js
 *  fails to load (e.g. due to a network error or syntax error in a large
 *  locale bundle).  Without this guard every call site that references
 *  the bare `t` symbol would throw `ReferenceError: t is not defined`
 *  and the entire onboarding wizard stops working.
 */
function _t(key, ...args) {
  // Try the global i18n function first; fall back to window.t (module scope),
  // then return the raw key so the UI is at least readable and never crashes
  // with "ReferenceError: t is not defined".
  try {
    var fn = (typeof t === 'function') ? t
           : (typeof window !== 'undefined' && typeof window.t === 'function') ? window.t
           : null;
    if (fn) return fn(key, ...args);
  } catch (e) { /* i18n failed — keep going */ }
  // Fallback: return the key itself — same behaviour as i18n.js's t()
  if (args.length) {
    return String(key).replace(/\{(\d+)\}/g, function(m, i) {
      return Object.prototype.hasOwnProperty.call(args, i) ? String(args[i]) : m;
    });
  }
  return key;
}

const ONBOARDING={status:null,step:0,steps:['database','owner','system','setup','workspace','finish'],form:{provider:'openrouter',workspace:'',model:'',apiKey:'',baseUrl:'',dbMode:'fields',dbDsn:'',dbHost:'localhost',dbPort:5432,dbDatabase:'intellect',dbUser:'intellect',dbPassword:'',dbSslMode:'prefer',skipDatabase:false,dbInitResult:null,dbUseExisting:false,dbUseConfiguredDsn:false,ownerName:'',ownerPassword:'',ownerPasswordConfirm:'',skipOwner:false},active:false,probe:{status:'idle',error:null,detail:'',models:null,probedKey:''},dbProbe:{status:'idle',error:null,detail:'',serverVersion:''}};

// ── Database probe ─────────────────────────────────────────────────────────
function _setDbProbeState(patch){
  // Preserve can_create from the previous state when not explicitly
  // overwritten so the "Create Database" button survives re-renders.
  if(!('can_create' in patch) && 'can_create' in ONBOARDING.dbProbe){
    patch.can_create = ONBOARDING.dbProbe.can_create;
  }
  ONBOARDING.dbProbe={...ONBOARDING.dbProbe,...patch};
  _renderOnboardingBody();
}

async function _testOnboardingPgConnection(){
  const form=ONBOARDING.form;
  // User is actively testing new connection parameters — do not reuse
  // the existing server-side DSN even if one was detected at load time.
  form.dbUseExisting=false;
  form.dbUseConfiguredDsn=false;
  const body={};
  if(form.dbMode==='dsn'){
    body.dsn=form.dbDsn.trim();
  }else{
    body.host=form.dbHost.trim()||'localhost';
    body.port=parseInt(form.dbPort)||5432;
    body.database=form.dbDatabase.trim()||'intellect';
    body.user=form.dbUser.trim()||'intellect';
    body.password=form.dbPassword||'';
    body.ssl_mode=form.dbSslMode||'prefer';
  }
  _setDbProbeState({status:'testing',error:null,detail:'',serverVersion:''});
  try{
    const res=await api('/api/onboarding/database/test',{method:'POST',body:JSON.stringify(body)});
    if(res&&res.ok){
      _setDbProbeState({status:'ok',error:null,detail:res.message||'',serverVersion:res.server_version||''});
      // Auto-advance to the next step when the connection test succeeds.
      // The user already clicked "Test Connection" — requiring a second
      // click on "Continue" for a confirmed-green connection is friction.
      setTimeout(()=>nextOnboardingStep(),300);
    }else{
      _setDbProbeState({status:'error',error:(res&&res.error)||'connection_failed',detail:(res&&res.message)||_t('onboarding_db_connection_error_detail')||'Connection failed',serverVersion:'',can_create:!!(res&&res.can_create)});
    }
  }catch(e){
    _setDbProbeState({status:'error',error:'connection_failed',detail:(e&&e.message)||String(e),serverVersion:'',can_create:false});
  }
}

async function _initOnboardingPgDatabase(){
  const form=ONBOARDING.form;
  const body={};
  if(form.dbUseConfiguredDsn){
    body.use_existing=true;
  }else if(form.dbMode==='dsn'){
    body.dsn=form.dbDsn.trim();
  }else{
    body.host=form.dbHost.trim()||'localhost';
    body.port=parseInt(form.dbPort)||5432;
    body.database=form.dbDatabase.trim()||'intellect';
    body.user=form.dbUser.trim()||'intellect';
    body.password=form.dbPassword||'';
    body.ssl_mode=form.dbSslMode||'prefer';
  }
  try{
    const res=await api('/api/onboarding/database/init',{method:'POST',body:JSON.stringify(body)});
    return res;
  }catch(e){
    return {ok:false,error:'init_failed',message:(e&&e.message)||String(e)};
  }
}

async function _createOnboardingPgDatabase(){
  const form=ONBOARDING.form;
  const body={};
  if(form.dbMode==='dsn'){
    body.dsn=form.dbDsn.trim();
  }else{
    body.host=form.dbHost.trim()||'localhost';
    body.port=parseInt(form.dbPort)||5432;
    body.database=form.dbDatabase.trim()||'intellect';
    body.user=form.dbUser.trim()||'intellect';
    body.password=form.dbPassword||'';
    body.ssl_mode=form.dbSslMode||'prefer';
  }
  _setDbProbeState({status:'testing',error:null,detail:'',serverVersion:'',can_create:false});
  try{
    const res=await api('/api/onboarding/database/create',{method:'POST',body:JSON.stringify(body)});
    if(res&&res.ok){
      // Database created — mark the connection as verified (we already
      // proved the credentials work by connecting to the 'postgres' DB)
      // and auto-advance.  nextOnboardingStep() will run schema init
      // (_initOnboardingPgDatabase) and move to the next step — no
      // extra Test Connection or Continue click needed.
      _setDbProbeState({status:'ok',error:null,detail:res.message||_t('onboarding_db_created')||'Database created successfully.',serverVersion:''});
      setTimeout(()=>nextOnboardingStep(),300);
    }else{
      _setDbProbeState({
        status:'error',
        error:(res&&res.error)||'create_failed',
        detail:(res&&res.message)||_t('onboarding_db_create_failed')||'Failed to create database',
        serverVersion:'',
        can_create:false
      });
    }
  }catch(e){
    _setDbProbeState({status:'error',error:'create_failed',detail:(e&&e.message)||String(e),serverVersion:'',can_create:false});
  }
}

function _onboardingSkipDatabase(){
  ONBOARDING.form.skipDatabase=true;
  nextOnboardingStep();
}

function _onboardingSkipOwner(){
  // When members.enabled is already true in config.yaml but no
  // provisioned owner exists, skipping would leave the system in an
  // invalid state: onboarding_completed=true but the first-run auth
  // window is open, causing a redirect loop between / and /login.
  const ownerStatus=((ONBOARDING.status||{}).owner)||{};
  if(!ownerStatus.owner_exists && ownerStatus.members_enabled){
    _setOnboardingNotice(
      _t('onboarding_owner_cannot_skip')||'An owner account is required when members are already enabled.',
      'warn'
    );
    return;
  }
  ONBOARDING.form.skipOwner=true;
  nextOnboardingStep();
}

// ── Onboarding base-URL probe (#1499) ───────────────────────────────────────
// Probes <base_url>/models so the wizard can validate the configured endpoint
// before persisting AND populate the model dropdown from the live catalog.
// Probe state lives on ONBOARDING.probe; the dropdown render and the
// nextOnboardingStep gate both consult it.

let _onboardingProbeTimer=null;

function _onboardingProbeKey(provider,baseUrl,apiKey){
  return `${provider||''}|${(baseUrl||'').trim().replace(/\/+$/,'')}|${apiKey||''}`;
}

function _setOnboardingProbeState(patch){
  ONBOARDING.probe={...ONBOARDING.probe,...patch};
  // Re-render body so probe status / model dropdown reflect new state.
  _renderOnboardingBody();
}

async function _runOnboardingProbe({force=false}={}){
  const provider=ONBOARDING.form.provider;
  const cat=_getOnboardingSetupProvider(provider);
  if(!cat||!cat.requires_base_url){
    _setOnboardingProbeState({status:'idle',error:null,detail:'',models:null,probedKey:''});
    return ONBOARDING.probe;
  }
  const baseUrl=(ONBOARDING.form.baseUrl||'').trim();
  if(!baseUrl){
    _setOnboardingProbeState({status:'idle',error:null,detail:'',models:null,probedKey:''});
    return ONBOARDING.probe;
  }
  const apiKey=(ONBOARDING.form.apiKey||'').trim();
  const key=_onboardingProbeKey(provider,baseUrl,apiKey);
  if(!force&&ONBOARDING.probe.probedKey===key&&ONBOARDING.probe.status!=='probing'){
    return ONBOARDING.probe;
  }
  _setOnboardingProbeState({status:'probing',error:null,detail:'',probedKey:key});
  try{
    const res=await api('/api/onboarding/probe',{method:'POST',body:JSON.stringify({provider,base_url:baseUrl,api_key:apiKey||undefined})});
    if(res&&res.ok){
      _setOnboardingProbeState({status:'ok',error:null,detail:'',models:Array.isArray(res.models)?res.models:[],probedKey:key});
      // If the user hasn't picked a model yet (or their pick is no longer in
      // the list), default to the first probed model so Continue isn't blocked
      // on an empty selection.
      const stillPresent=ONBOARDING.form.model&&(res.models||[]).some(m=>m.id===ONBOARDING.form.model);
      if(!stillPresent&&(res.models||[]).length>0){
        ONBOARDING.form.model=res.models[0].id;
        _renderOnboardingBody();
      }
    }else{
      const err=(res&&res.error)||'unreachable';
      const detail=(res&&res.detail)||'';
      _setOnboardingProbeState({status:'error',error:err,detail,models:null,probedKey:key});
    }
  }catch(e){
    _setOnboardingProbeState({status:'error',error:'unreachable',detail:(e&&e.message)||String(e),models:null,probedKey:key});
  }
  return ONBOARDING.probe;
}

function _scheduleOnboardingProbe(){
  if(_onboardingProbeTimer)clearTimeout(_onboardingProbeTimer);
  _onboardingProbeTimer=setTimeout(()=>{_runOnboardingProbe();},400);
}

function _onboardingProbeMessage(probe){
  if(!probe||probe.status==='idle')return '';
  if(probe.status==='probing')return _t('onboarding_probe_probing')||'Testing connection…';
  if(probe.status==='ok'){
    const n=(probe.models||[]).length;
    const tmpl=_t('onboarding_probe_ok')||'Connected. {n} model(s) available.';
    return tmpl.replace('{n}',String(n));
  }
  // status === 'error'
  const errKey='onboarding_probe_error_'+probe.error;
  const localized=_t(errKey);
  // i18n.js's `_t()` returns the key itself when missing — fall back to a generic message.
  const heading=(localized&&localized!==errKey)?localized:(_t('onboarding_probe_error_generic')||'Could not reach the configured base URL.');
  const detail=probe.detail?` (${probe.detail})`:'';
  return heading+detail;
}

function _getOnboardingSetupProviders(){
  return (((ONBOARDING.status||{}).setup||{}).providers)||[];
}

function _getOnboardingSetupProvider(id){
  return _getOnboardingSetupProviders().find(p=>p.id===id)||null;
}

function _getOnboardingSetupCategories(){
  return (((ONBOARDING.status||{}).setup||{}).categories)||[];
}

/** Render the provider <select> with <optgroup> per category. */
function _renderProviderSelectOptions(selectedId){
  const providers=_getOnboardingSetupProviders();
  const categories=_getOnboardingSetupCategories();
  const provMap={};
  providers.forEach(p=>{provMap[p.id]=p;});
  if(!categories.length){
    // Fallback: flat list when no categories are available.
    return providers.map(p=>`<option value="${esc(p.id)}">${esc(p.label)}${p.quick?' — '+esc(_t('onboarding_quick_setup_badge')):''}</option>`).join('');
  }
  return categories.map(cat=>{
    const opts=cat.providers.map(pid=>{
      const p=provMap[pid];
      if(!p)return '';
      return `<option value="${esc(p.id)}"${p.id===selectedId?' selected':''}>${esc(p.label)}${p.quick?' — '+esc(_t('onboarding_quick_setup_badge')):''}</option>`;
    }).join('');
    return `<optgroup label="${esc(_t('provider_category_'+cat.id)||cat.label)}">${opts}</optgroup>`;
  }).join('');
}

function _getOnboardingCurrentSetup(){
  return (((ONBOARDING.status||{}).setup||{}).current)||{};
}

function _onboardingStepMeta(key){
  return ({
    database:{title:_t('onboarding_step_database_title'),desc:_t('onboarding_step_database_desc')},
    system:{title:_t('onboarding_step_system_title'),desc:_t('onboarding_step_system_desc')},
    setup:{title:_t('onboarding_step_setup_title'),desc:_t('onboarding_step_setup_desc')},
    workspace:{title:_t('onboarding_step_workspace_title'),desc:_t('onboarding_step_workspace_desc')},
    owner:{title:_t('onboarding_step_owner_title'),desc:_t('onboarding_step_owner_desc')},
    finish:{title:_t('onboarding_step_finish_title'),desc:_t('onboarding_step_finish_desc')}
  })[key];
}

function _renderOnboardingSteps(){
  const wrap=$('onboardingSteps');
  if(!wrap)return;
  wrap.innerHTML='';
  ONBOARDING.steps.forEach((key,idx)=>{
    const meta=_onboardingStepMeta(key);
    const item=document.createElement('div');
    item.className='onboarding-step'+(idx===ONBOARDING.step?' active':idx<ONBOARDING.step?' done':'');
    item.innerHTML=`<div class="onboarding-step-index">${idx+1}</div><div><div class="onboarding-step-title">${esc(meta.title)}</div><div class="onboarding-step-desc">${esc(meta.desc)}</div></div>`;
    wrap.appendChild(item);
  });
}

function _setOnboardingNotice(msg,kind='info'){
  const el=$('onboardingNotice');
  if(!el)return;
  if(!msg){el.style.display='none';el.textContent='';el.className='onboarding-status';return;}
  el.style.display='block';
  el.className='onboarding-status '+kind;
  el.textContent=msg;
}

function _getOnboardingWorkspaceChoices(){
  const items=((ONBOARDING.status||{}).workspaces||{}).items||[];
  return items.length?items:[{name:'Home',path:ONBOARDING.form.workspace||''}];
}

function _getOnboardingProviderModelChoices(){
  const provider=_getOnboardingSetupProvider(ONBOARDING.form.provider);
  // Probe-discovered models (#1499) take precedence over the static catalog
  // for providers with requires_base_url=True.  The catalog ships an empty
  // list for self-hosted providers (lmstudio, ollama, custom) — without the
  // probe the user had nothing to pick from.
  if(provider&&provider.requires_base_url&&ONBOARDING.probe&&ONBOARDING.probe.status==='ok'&&Array.isArray(ONBOARDING.probe.models)&&ONBOARDING.probe.models.length){
    return ONBOARDING.probe.models;
  }
  return provider?(provider.models||[]):[];
}

function _renderOnboardingBaseUrlField(showBaseUrl){
  // Renders the base_url input PLUS the probe status banner / Test button
  // when the active provider has requires_base_url=True (#1499).  Returns
  // the empty string when the active provider does not require a base URL,
  // so the existing call sites can continue to template-interpolate this in
  // place of the previous inline `<label …>` snippet.
  if(!showBaseUrl)return '';
  const probe=ONBOARDING.probe||{status:'idle'};
  const msg=_onboardingProbeMessage(probe);
  let banner='';
  if(msg){
    const cls={ok:'onboarding-probe-ok',probing:'onboarding-probe-probing',error:'onboarding-probe-error'}[probe.status]||'';
    banner=`<p class="onboarding-copy onboarding-probe-banner ${cls}">${esc(msg)}</p>`;
  }
  const testBtnLabel=_t('onboarding_probe_test_button')||'Test connection';
  const testBtnDisabled=(probe.status==='probing')?'disabled':'';
  return `<label class="onboarding-field"><span>${_t('onboarding_base_url_label')}</span><input id="onboardingBaseUrlInput" value="${esc(ONBOARDING.form.baseUrl||'')}" placeholder="${_t('onboarding_base_url_placeholder')}" oninput="ONBOARDING.form.baseUrl=this.value;_scheduleOnboardingProbe()" onblur="_runOnboardingProbe()"></label><div class="onboarding-probe-row"><button type="button" class="onboarding-probe-btn" ${testBtnDisabled} onclick="_runOnboardingProbe({force:true})">${esc(testBtnLabel)}</button></div>${banner}`;
}

function _renderOnboardingApiKeyField(){
  // Renders the API-key input.  For providers flagged `key_optional` in the
  // setup catalog (lmstudio, ollama, custom — typically self-hosted servers
  // that run keyless by default), the field shows an "(optional)" hint and
  // empty input is accepted on Continue.  Pre-#1499-third-sub-bug-fix the
  // wizard required a non-empty string here even for keyless installs, which
  // forced users to type random gibberish to clear onboarding.
  const provider=_getOnboardingSetupProvider(ONBOARDING.form.provider);
  const keyOptional=!!(provider&&provider.key_optional);
  const labelKey=keyOptional?'onboarding_api_key_label_optional':'onboarding_api_key_label';
  const placeholderKey=keyOptional?'onboarding_api_key_placeholder_optional':'onboarding_api_key_placeholder';
  const helpHtml=keyOptional?`<p class="onboarding-copy onboarding-api-key-help">${esc(_t('onboarding_api_key_help_keyless')||'')}</p>`:'';
  return `<label class="onboarding-field" id="onboardingApiKeyField"><span>${_t(labelKey)}</span><input id="onboardingApiKeyInput" type="password" value="${esc(ONBOARDING.form.apiKey||'')}" placeholder="${_t(placeholderKey)}" oninput="ONBOARDING.form.apiKey=this.value" onblur="_runOnboardingProbe()"></label>${helpHtml}`;
}

function _getOnboardingSelectedModel(){
  return ONBOARDING.form.model||'';
}

function _renderOnboardingModelField(){
  const choices=_getOnboardingProviderModelChoices();
  if(ONBOARDING.form.provider==='custom'){
    return `<label class="onboarding-field"><span>${_t('onboarding_model_label')}</span><input id="onboardingModelInput" value="${esc(_getOnboardingSelectedModel())}" placeholder="${_t('onboarding_custom_model_placeholder')}" oninput="ONBOARDING.form.model=this.value"></label><p class="onboarding-copy">${_t('onboarding_custom_model_help')}</p>`;
  }
  const options=choices.map(m=>`<option value="${esc(m.id)}">${esc(m.label)}</option>`).join('');
  return `<label class="onboarding-field"><span>${_t('onboarding_model_label')}</span><select id="onboardingModelSelect" onchange="ONBOARDING.form.model=this.value">${options}</select></label><p class="onboarding-copy">${_t('onboarding_model_help')||_t('onboarding_workspace_help')}</p>`;
}

function _renderOnboardingProviderOAuthField(provider){
  if(!provider||provider.oauth_provider!=='anthropic')return '';
  return `<div class="onboarding-oauth-card onboarding-oauth-pending" style="margin-top:12px">
    <div class="onboarding-oauth-icon">🔑</div>
    <div style="flex:1">
      <strong>${_t('onboarding_oauth_anthropic_card_title')||'Use Claude Code OAuth instead'}</strong>
      <p style="margin-top:6px;color:var(--muted);font-size:13px">${_t('onboarding_oauth_anthropic_card_body')||'<strong>Claude Code subscription credentials are not the same as an Anthropic API key.</strong> Use this path only when you want Intellect to use Claude Code credentials already available on the server, or start a short polling flow while you complete <code>claude setup-token</code> on the host.'}</p>
      <div style="margin-top:10px;display:flex;gap:8px;align-items:center;flex-wrap:wrap"><button class="sm-btn" id="anthropicOAuthBtn" onclick="startAnthropicOAuth()" type="button">${_t('onboarding_oauth_anthropic_button')||'Login with Claude Code'}</button></div>
      <div id="anthropicOAuthFlow" style="display:none;margin-top:12px"></div>
    </div>
  </div>`;
}

function _providerStatusLabel(system){
  if(system.chat_ready) return _t('onboarding_check_provider_ready');
  if(system.provider_configured) return _t('onboarding_check_provider_partial');
  return _t('onboarding_check_provider_pending');
}

function _renderOnboardingBody(){
  const body=$('onboardingBody');
  if(!body||!ONBOARDING.status)return;
  const key=ONBOARDING.steps[ONBOARDING.step];
  const system=ONBOARDING.status.system||{};
  const settings=ONBOARDING.status.settings||{};
  const setup=ONBOARDING.status.setup||{};
  const nextBtn=$('onboardingNextBtn');
  const backBtn=$('onboardingBackBtn');
  if(backBtn) backBtn.style.display=ONBOARDING.step>0?'':'none';
  if(nextBtn) nextBtn.textContent=key==='finish'?_t('onboarding_open'):_t('onboarding_continue');

  if(key==='database'){
    const dbStatus=ONBOARDING.status.database||{};
    const probe=ONBOARDING.dbProbe||{};
    const dbDepsOk=!!dbStatus.pg_deps_available;
    const dbConfigured=!!dbStatus.pg_configured;
    const dbConnected=!!dbStatus.pg_connected;
    let notice='';
    let noticeType='info';
    if(!dbDepsOk){
      notice=_t('onboarding_db_deps_missing')||'PostgreSQL dependencies not installed. The agent will use SQLite for data storage. You can skip this step or install: pip install intellect-team[db-postgresql]';
      noticeType='warn';
    }else if(ONBOARDING.form.skipDatabase){
      notice=_t('onboarding_db_skipped')||'Skipped. The agent will use SQLite for data storage.';
      noticeType='info';
    }else if(probe.status==='ok'){
      notice=(_t('onboarding_db_connection_ok')||'Connected to PostgreSQL')+(probe.serverVersion?': '+probe.serverVersion:'');
      noticeType='success';
    }else if(probe.status==='error'){
      if(probe.error==='database_not_found' && probe.can_create){
        notice=(_t('onboarding_db_not_found_notice')||'Database does not exist yet. Click "Create Database" to create it and set up the schema.')||(probe.detail||'');
        noticeType='info';
      }else{
        notice=(_t('onboarding_db_connection_error')||'Connection failed')+': '+((probe.detail)||_t('onboarding_db_unknown_error')||'Unknown error');
        noticeType='warn';
      }
    }else if(dbConnected){
      notice=_t('onboarding_db_already_connected')||'Already connected to PostgreSQL.';
      noticeType='success';
    }
    // §4.4 — surface the master-key state on the database step.  'invalid'
    // is operator-actionable (we never overwrite a set key); 'unset' on a
    // working connection announces that init will generate one.
    const skStatus=dbStatus.secret_key_status||'';
    if(skStatus==='invalid'){
      notice=(notice?notice+' ':'')+(_t('onboarding_db_secret_key_invalid')||'INTELLECT_SECRET_KEY is set but invalid (needs 32-byte base64) — database secrets would be stored in PLAINTEXT. Fix it manually; onboarding never overwrites an existing key.');
      noticeType='warn';
    }else if(skStatus==='unset'&&(dbConnected||probe.status==='ok')){
      notice=(notice?notice+' ':'')+(_t('onboarding_db_secret_key_generate')||'A master encryption key (INTELLECT_SECRET_KEY) will be generated into .env during initialization.');
      if(noticeType==='success') noticeType='info';
    }
    _setOnboardingNotice(notice,noticeType);

    const defaults=dbStatus.defaults||{};
    const isDsnMode=ONBOARDING.form.dbMode==='dsn';
    const canTest=dbDepsOk && (isDsnMode?ONBOARDING.form.dbDsn.trim():ONBOARDING.form.dbHost.trim());
    const canInit=probe.status==='ok';

    body.innerHTML=`
      <div class="onboarding-database-section">
        <div class="onboarding-database-card">
          ${!dbDepsOk?`
            <div class="onboarding-check warn">
              <strong>${_t('onboarding_db_deps_title')||'PostgreSQL Extras Required'}</strong>
              <span>${_t('onboarding_db_deps_help')||'Run: pip install "intellect-team[db-postgresql]"'}</span>
            </div>
          `:''}
          ${dbConnected&&!ONBOARDING.form.skipDatabase?`
            <div class="onboarding-check ok">
              <strong>${_t('onboarding_db_already_configured')||'Already Configured'}</strong>
              <span>${_t('onboarding_db_already_configured_desc')||'PostgreSQL is already set up. Click Continue to use it, or reconfigure below.'}</span>
            </div>
          `:''}
          <div class="onboarding-database-mode-toggle">
            <label class="onboarding-radio-label">
              <input type="radio" name="onboardingDbMode" value="fields" ${!isDsnMode?'checked':''} onchange="ONBOARDING.form.dbMode='fields';ONBOARDING.dbProbe={status:'idle',error:null,detail:'',serverVersion:''};_renderOnboardingBody();">
              <span>${_t('onboarding_db_mode_fields')||'Connection Fields'}</span>
            </label>
            <label class="onboarding-radio-label">
              <input type="radio" name="onboardingDbMode" value="dsn" ${isDsnMode?'checked':''} onchange="ONBOARDING.form.dbMode='dsn';ONBOARDING.dbProbe={status:'idle',error:null,detail:'',serverVersion:''};_renderOnboardingBody();">
              <span>${_t('onboarding_db_mode_dsn')||'Connection String (DSN)'}</span>
            </label>
          </div>
          ${isDsnMode?`
            <label class="onboarding-field">
              <span>${_t('onboarding_db_dsn_label')||'PostgreSQL DSN'}</span>
              <input type="text" id="onboardingDbDsn" value="${esc(ONBOARDING.form.dbDsn||'')}" placeholder="postgresql://user:password@host:5432/database" onchange="ONBOARDING.form.dbDsn=this.value;ONBOARDING.dbProbe={status:'idle',error:null,detail:'',serverVersion:''};">
            </label>
          `:`
            <div class="onboarding-database-fields">
              <label class="onboarding-field" style="flex:1">
                <span>${_t('onboarding_db_host')||'Host'}</span>
                <input type="text" id="onboardingDbHost" value="${esc(ONBOARDING.form.dbHost||defaults.host||'localhost')}" placeholder="localhost" onchange="ONBOARDING.form.dbHost=this.value;ONBOARDING.dbProbe={status:'idle',error:null,detail:'',serverVersion:''};">
              </label>
              <label class="onboarding-field" style="max-width:100px">
                <span>${_t('onboarding_db_port')||'Port'}</span>
                <input type="number" id="onboardingDbPort" value="${ONBOARDING.form.dbPort||defaults.port||5432}" placeholder="5432" onchange="ONBOARDING.form.dbPort=parseInt(this.value)||5432;ONBOARDING.dbProbe={status:'idle',error:null,detail:'',serverVersion:''};">
              </label>
            </div>
            <div class="onboarding-database-fields">
              <label class="onboarding-field" style="flex:1">
                <span>${_t('onboarding_db_name')||'Database'}</span>
                <input type="text" id="onboardingDbDatabase" value="${esc(ONBOARDING.form.dbDatabase||defaults.database||'intellect')}" placeholder="intellect" onchange="ONBOARDING.form.dbDatabase=this.value;ONBOARDING.dbProbe={status:'idle',error:null,detail:'',serverVersion:''};">
              </label>
              <label class="onboarding-field" style="flex:1">
                <span>${_t('onboarding_db_ssl_mode')||'SSL Mode'}</span>
                <select id="onboardingDbSslMode" onchange="ONBOARDING.form.dbSslMode=this.value;ONBOARDING.dbProbe={status:'idle',error:null,detail:'',serverVersion:''};">
                  <option value="prefer" ${(ONBOARDING.form.dbSslMode||'prefer')==='prefer'?'selected':''}>prefer</option>
                  <option value="require" ${ONBOARDING.form.dbSslMode==='require'?'selected':''}>require</option>
                  <option value="disable" ${ONBOARDING.form.dbSslMode==='disable'?'selected':''}>disable</option>
                  <option value="verify-full" ${ONBOARDING.form.dbSslMode==='verify-full'?'selected':''}>verify-full</option>
                </select>
              </label>
            </div>
            <div class="onboarding-database-fields">
              <label class="onboarding-field" style="flex:1">
                <span>${_t('onboarding_db_user')||'User'}</span>
                <input type="text" id="onboardingDbUser" value="${esc(ONBOARDING.form.dbUser||defaults.user||'intellect')}" placeholder="intellect" onchange="ONBOARDING.form.dbUser=this.value;ONBOARDING.dbProbe={status:'idle',error:null,detail:'',serverVersion:''};">
              </label>
              <label class="onboarding-field" style="flex:1">
                <span>${_t('onboarding_db_password')||'Password'}</span>
                <input type="password" id="onboardingDbPassword" value="${esc(ONBOARDING.form.dbPassword||'')}" placeholder="(optional)" onchange="ONBOARDING.form.dbPassword=this.value;ONBOARDING.dbProbe={status:'idle',error:null,detail:'',serverVersion:''};">
              </label>
            </div>
          `}
          <div class="onboarding-database-probe-status">
            ${probe.status==='testing'?`
              <div class="onboarding-probe-status testing">${_t('onboarding_db_testing')||'Testing connection…'}</div>
            `:probe.status==='ok'?`
              <div class="onboarding-probe-status ok">${_t('onboarding_db_test_ok')||'✓ Connection successful'} ${probe.serverVersion?' — '+esc(probe.serverVersion):''}</div>
            `:probe.status==='error'?`
              <div class="onboarding-probe-status error">${_t('onboarding_db_test_error')||'✗ Connection failed'}: ${esc(probe.detail||probe.error||'')}</div>
              ${probe.error==='database_not_found' && probe.can_create?`
                <div class="onboarding-database-create-section" style="margin-top:12px;padding:14px;background:var(--panel-bg);border-radius:8px;border:1px solid var(--border-color)">
                  <p style="margin:0 0 6px"><strong>${_t('onboarding_db_create_prompt')||'The database does not exist yet.'}</strong></p>
                  <p class="onboarding-copy" style="margin:0 0 12px;color:var(--secondary-text-color)">${_t('onboarding_db_create_desc')||'Click the button below to create it, initialize the schema, and continue — all in one step.'}</p>
                  <button class="sm-btn primary" id="onboardingDbCreateBtn" onclick="_createOnboardingPgDatabase()" type="button" ${probe.status==='testing'?'disabled':''}>${_t('onboarding_db_create_btn')||'Create Database & Continue'}</button>
                </div>
              `:''}
            `:''}
          </div>
          <div class="onboarding-database-actions" style="display:flex;gap:10px">
            <button class="sm-btn" id="onboardingDbTestBtn" onclick="_testOnboardingPgConnection()" type="button" ${!canTest?'disabled':''} style="flex:0 0 60%">${_t('onboarding_db_test_btn')||'Test Connection'}</button>
            <button class="sm-btn" onclick="_onboardingSkipDatabase()" type="button" style="flex:0 0 calc(40% - 10px)">${_t('onboarding_db_skip')||'Skip — use SQLite instead'}</button>
          </div>
        </div>
      </div>`;
    return;
  }

  if(key==='system'){
    const intellectOk=system.intellect_found&&system.imports_ok;
    const setupOk=!!system.chat_ready;
    const _note = setupOk ? _t('onboarding_notice_system_ready')
      : intellectOk ? (system.provider_note && system.provider_note.indexOf('not fully importable')===-1 ? system.provider_note : _t('onboarding_notice_system_unavailable'))
      : _t('onboarding_notice_agent_missing');
    _setOnboardingNotice(_note, setupOk?'success':(intellectOk?'info':'warn'));
    body.innerHTML=`
      <div class="onboarding-panel-grid">
        <div class="onboarding-check ${intellectOk?'ok':'warn'}"><strong>${_t('onboarding_check_agent')}</strong><span>${intellectOk?_t('onboarding_check_agent_ready'):_t('onboarding_check_agent_missing')}</span></div>
        <div class="onboarding-check ${(setupOk?'ok':system.provider_configured?'warn':'muted')}"><strong>${_t('onboarding_check_provider')}</strong><span>${_providerStatusLabel(system)}</span></div>
      </div>
      <div class="onboarding-copy">
        <p><strong>${_t('onboarding_config_file')}</strong> ${esc(system.config_path||_t('onboarding_unknown'))}</p>
        <p><strong>${_t('onboarding_env_file')}</strong> ${esc(system.env_path||_t('onboarding_unknown'))}</p>
        <p>${esc(system.provider_note||'')}</p>
        ${system.current_provider?`<p><strong>${_t('onboarding_current_provider')}</strong> ${esc(system.current_provider)}${system.current_model?` — ${esc(system.current_model)}`:''}</p>`:''}
        ${system.current_base_url?`<p><strong>${_t('onboarding_base_url_label')}</strong> ${esc(system.current_base_url)}</p>`:''}
        ${system.missing_modules&&system.missing_modules.length?`<p><strong>${_t('onboarding_missing_imports')}</strong> ${esc(system.missing_modules.join(', '))}</p>`:''}
      </div>`;
    return;
  }

  if(key==='setup'){
    const selectedId=ONBOARDING.form.provider;
    const groupedOptions=_renderProviderSelectOptions(selectedId);
    const provider=_getOnboardingSetupProvider(selectedId)||_getOnboardingSetupProviders()[0]||null;
    const showBaseUrl=provider&&provider.requires_base_url;
    const keyHelp=provider
      ? (provider.id==='anthropic'
        ? (_t('onboarding_anthropic_key_help')||'Anthropic API key path: paste an Anthropic Console API key here. This is separate from a Claude Code subscription; use the Claude Code OAuth card if you want subscription credentials instead.')
        : `${_t('onboarding_api_key_help_prefix')} ${esc(provider.env_var)}.`)
      : '';

    // OAuth provider path: configured via CLI, no API key input needed.
    const currentIsOauth=!!(ONBOARDING.status.setup||{}).current_is_oauth;
    const currentProviderName=((ONBOARDING.status.setup||{}).current||{}).provider||'';
    if(currentIsOauth){
      const isReady=!!(ONBOARDING.status.system||{}).chat_ready;
      const providerLabel=esc(currentProviderName);
      const codexOauthPendingBody=currentProviderName==='openai-codex'
        ? _t('onboarding_oauth_codex_pending_body')||'This instance is configured to use <strong>openai-codex</strong>, which uses OAuth rather than an API key. Use the button below to authenticate with ChatGPT, then continue once provider status refreshes.'
        : _t('onboarding_oauth_provider_not_ready_body').replace('{provider}',providerLabel);
      if(isReady){
        _setOnboardingNotice(_t('onboarding_notice_setup_already_ready'),'success');
        body.innerHTML=`
          <div class="onboarding-oauth-card onboarding-oauth-ready">
            <div class="onboarding-oauth-icon">✓</div>
            <div>
              <strong>${_t('onboarding_oauth_provider_ready_title')}</strong>
              <p>${_t('onboarding_oauth_provider_ready_body').replace('{provider}',providerLabel)}</p>
            </div>
          </div>
          <p class="onboarding-copy" style="margin-top:20px">${_t('onboarding_oauth_switch_hint')}</p>
          <label class="onboarding-field">
            <span>${_t('onboarding_provider_label')}</span>
            <select id="onboardingProviderSelect" onchange="syncOnboardingProvider(this.value)">${groupedOptions}</select>
          </label>
          ${_renderOnboardingApiKeyField()}
          ${_renderOnboardingBaseUrlField(showBaseUrl)}
          <p class="onboarding-copy">${keyHelp}</p>`;
      } else {
        _setOnboardingNotice(_t('onboarding_notice_setup_required'),'warn');
        body.innerHTML=`
          <div class="onboarding-oauth-card onboarding-oauth-pending">
            <div class="onboarding-oauth-icon">⚠</div>
            <div style="flex:1">
              <strong>${_t('onboarding_oauth_provider_not_ready_title')}</strong>
              <p>${codexOauthPendingBody}</p>
              ${currentProviderName==='openai-codex'?`<div style="margin-top:12px;display:flex;gap:8px;align-items:center;flex-wrap:wrap"><button class="sm-btn" id="codexOAuthBtn" onclick="startCodexOAuth()" type="button">${_t('oauth_login_codex')}</button></div><div id="codexOAuthFlow" style="display:none;margin-top:12px"></div>`:''}
            </div>
          </div>
          <p class="onboarding-copy" style="margin-top:20px">${_t('onboarding_oauth_switch_hint')}</p>
          <label class="onboarding-field">
            <span>${_t('onboarding_provider_label')}</span>
            <select id="onboardingProviderSelect" onchange="syncOnboardingProvider(this.value)">${groupedOptions}</select>
          </label>
          ${_renderOnboardingApiKeyField()}
          ${_renderOnboardingBaseUrlField(showBaseUrl)}
          <p class="onboarding-copy">${keyHelp}</p>`;
      }
      return;
    }

    _setOnboardingNotice(system.chat_ready?_t('onboarding_notice_setup_already_ready'):_t('onboarding_notice_setup_required'),system.chat_ready?'success':'info');
    body.innerHTML=`
      <label class="onboarding-field">
        <span>${_t('onboarding_provider_label')}</span>
        <select id="onboardingProviderSelect" onchange="syncOnboardingProvider(this.value)">${groupedOptions}</select>
      </label>
      ${_renderOnboardingApiKeyField()}
      ${_renderOnboardingProviderOAuthField(provider)}
      ${_renderOnboardingBaseUrlField(showBaseUrl)}
      <p class="onboarding-copy">${keyHelp}</p>
      ${showBaseUrl?`<p class="onboarding-copy">${_t('onboarding_base_url_help')}</p>`:''}
      <p class="onboarding-copy">${esc(setup.unsupported_note||'')||''}</p>`;
    return;
  }

  if(key==='workspace'){
    const workspaceOptions=_getOnboardingWorkspaceChoices().map(ws=>`<option value="${esc(ws.path)}">${esc(ws.name||ws.path)} — ${esc(ws.path)}</option>`).join('');
    _setOnboardingNotice(_t('onboarding_notice_workspace'), 'info');
    body.innerHTML=`
      <label class="onboarding-field">
        <span>${_t('onboarding_workspace_label')}</span>
        <select id="onboardingWorkspaceSelect" onchange="syncOnboardingWorkspaceSelect(this.value)">${workspaceOptions}</select>
      </label>
      <label class="onboarding-field">
        <span>${_t('onboarding_workspace_or_path')}</span>
        <input id="onboardingWorkspaceInput" value="${esc(ONBOARDING.form.workspace||'')}" placeholder="${_t('onboarding_workspace_placeholder')}" oninput="ONBOARDING.form.workspace=this.value">
      </label>
      ${_renderOnboardingModelField()}`;
    const wsSel=$('onboardingWorkspaceSelect');
    if(wsSel && ONBOARDING.form.workspace) wsSel.value=ONBOARDING.form.workspace;
    const modelSel=$('onboardingModelSelect');
    if(modelSel && ONBOARDING.form.model) modelSel.value=ONBOARDING.form.model;
    return;
  }

  if(key==='owner'){
    const ownerStatus=ONBOARDING.status.owner||{};
    const ownerExists=!!ownerStatus.owner_exists;
    const hasMembersTable=!!ownerStatus.members_table_exists;
    let ownerNotice='';
    let ownerNoticeType='info';
    if(ownerExists){
      ownerNotice=_t('onboarding_owner_already_exists')||'Owner account already exists. Click Continue to proceed.';
      ownerNoticeType='success';
    }else if(ONBOARDING.form.skipOwner){
      ownerNotice=_t('onboarding_owner_skip_confirm')||'Skipped. You can create an admin account later in Settings.';
      ownerNoticeType='info';
    }else if(!hasMembersTable){
      ownerNotice=_t('onboarding_owner_no_members_table')||'Database tables are not yet initialized. Complete the Database step first, or skip this step.';
      ownerNoticeType='warn';
    }else{
      ownerNotice=_t('onboarding_owner_notice')||'Create the first administrator account. This owner can manage members, teams, and projects.';
      ownerNoticeType='info';
    }
    const canSkipOwner = ownerExists || !ownerStatus.members_enabled;
    _setOnboardingNotice(ownerNotice,ownerNoticeType);

    body.innerHTML=`
      <div class="onboarding-database-card">
        ${ownerExists?`
          <div class="onboarding-check ok">
            <strong>${_t('onboarding_owner_already_created')||'Owner Account'}</strong>
            <span>${_t('onboarding_owner_already_created_desc')||'An owner already exists. You can continue to finish setup.'}</span>
          </div>
        `:hasMembersTable?`
          <label class="onboarding-field">
            <span>${_t('onboarding_owner_name_label')||'Display Name'}</span>
            <input type="text" id="onboardingOwnerName" value="${esc(ONBOARDING.form.ownerName||'')}" placeholder="Admin" maxlength="128" oninput="ONBOARDING.form.ownerName=this.value">
            <span class="onboarding-field-hint">${_t('onboarding_owner_name_hint')||'Letters, numbers, spaces, dots, hyphens, and Unicode script characters'}</span>
          </label>
          <label class="onboarding-field">
            <span>${_t('onboarding_owner_password_label')||'Password'}</span>
            <input type="password" id="onboardingOwnerPassword" value="${esc(ONBOARDING.form.ownerPassword||'')}" placeholder="(at least 8 characters)" oninput="ONBOARDING.form.ownerPassword=this.value">
          </label>
          <label class="onboarding-field">
            <span>${_t('onboarding_owner_password_confirm_label')||'Confirm Password'}</span>
            <input type="password" id="onboardingOwnerPasswordConfirm" value="${esc(ONBOARDING.form.ownerPasswordConfirm||'')}" placeholder="" oninput="ONBOARDING.form.ownerPasswordConfirm=this.value">
          </label>
          <div class="onboarding-owner-validation" id="onboardingOwnerValidation">
            ${ONBOARDING.form.ownerPassword&&ONBOARDING.form.ownerPassword.length<8?`<div class="onboarding-probe-status error">${_t('onboarding_owner_password_min_length')||'Password must be at least 8 characters'}</div>`:''}
            ${ONBOARDING.form.ownerPassword&&ONBOARDING.form.ownerPasswordConfirm&&ONBOARDING.form.ownerPassword!==ONBOARDING.form.ownerPasswordConfirm?`<div class="onboarding-probe-status error">${_t('onboarding_owner_password_mismatch')||'Passwords do not match'}</div>`:''}
          </div>
        `:`
          <div class="onboarding-check warn">
            <strong>${_t('onboarding_owner_no_members_table')||'No Members Table'}</strong>
            <span>${_t('onboarding_owner_no_members_table_desc')||'The database must be initialized before creating an owner account. Skip this step or go back to the Database setup.'}</span>
          </div>
        `}
      </div>
      <div class="onboarding-database-footer">
        ${canSkipOwner?`
          <button class="muted-btn" onclick="_onboardingSkipOwner()" type="button">${_t('onboarding_owner_skip')||'Skip — configure later in Settings'}</button>
        `:`
          <div class="onboarding-check warn" style="margin-top:0">
            <span>${_t('onboarding_owner_required_for_skip')||'An owner account is required. Multi-user members are already enabled — you must create an owner to finish onboarding.'}</span>
          </div>
        `}
      </div>`;
    return;
  }

  const provider=_getOnboardingSetupProvider(ONBOARDING.form.provider);
  _setOnboardingNotice(_t('onboarding_notice_finish'), 'success');
  body.innerHTML=`
    <div class="onboarding-summary">
      <div><strong>${_t('onboarding_provider_label')}</strong><span>${esc((provider&&provider.label)||ONBOARDING.form.provider||_t('onboarding_not_set'))}</span></div>
      <div><strong>${_t('onboarding_model_label')}</strong><span>${esc(_getOnboardingSelectedModel()||_t('onboarding_not_set'))}</span></div>
      <div><strong>${_t('onboarding_workspace_label')}</strong><span>${esc(ONBOARDING.form.workspace||_t('onboarding_not_set'))}</span></div>
    </div>
    ${ONBOARDING.form.baseUrl?`<p class="onboarding-copy"><strong>${_t('onboarding_base_url_label')}</strong> ${esc(ONBOARDING.form.baseUrl)}</p>`:''}
    <p class="onboarding-copy">${_t('onboarding_finish_help')}</p>`;
}

function syncOnboardingWorkspaceSelect(value){
  ONBOARDING.form.workspace=value;
  const input=$('onboardingWorkspaceInput');
  if(input) input.value=value;
}

function syncOnboardingProvider(value){
  const provider=_getOnboardingSetupProvider(value);
  ONBOARDING.form.provider=value;
  if(provider){
    if(!ONBOARDING.form.model || !_getOnboardingProviderModelChoices().some(m=>m.id===ONBOARDING.form.model) || value==='custom'){
      ONBOARDING.form.model=provider.default_model||'';
    }
    if(provider.requires_base_url){
      ONBOARDING.form.baseUrl=ONBOARDING.form.baseUrl||provider.default_base_url||'';
    }else{
      ONBOARDING.form.baseUrl=provider.default_base_url||'';
    }
  }
  _renderOnboardingBody();
}

async function loadOnboardingWizard(){
  try{
    const status=await api('/api/onboarding/status');
    ONBOARDING.status=status;
    const current=((status.setup||{}).current)||{};
    ONBOARDING.form.provider=current.provider||'openrouter';
    ONBOARDING.form.workspace=(status.workspaces&&status.workspaces.last)||status.settings.default_workspace||'';
    ONBOARDING.form.model=status.settings.default_model||current.model||'';
    ONBOARDING.form.apiKey='';
    ONBOARDING.form.baseUrl=current.base_url||'';
    // Populate database step defaults from status
    const dbStatus=status.database||{};
    const dbDefaults=dbStatus.defaults||{};
    ONBOARDING.form.dbHost=dbDefaults.host||'localhost';
    ONBOARDING.form.dbPort=dbDefaults.port||5432;
    ONBOARDING.form.dbDatabase=dbDefaults.database||'intellect';
    ONBOARDING.form.dbUser=dbDefaults.user||'intellect';
    ONBOARDING.form.dbDsn=dbStatus.pg_connected?(dbStatus.storage_backend==='postgresql'?'':''):'';
    ONBOARDING.form.dbSslMode='prefer';
    ONBOARDING.form.skipDatabase=false;
    ONBOARDING.form.dbUseExisting=false;
    ONBOARDING.form.dbUseConfiguredDsn=false;
    ONBOARDING.dbProbe={status:'idle',error:null,detail:'',serverVersion:''};
    if(dbStatus.pg_connected){
      ONBOARDING.form.dbUseConfiguredDsn=true;
      ONBOARDING.dbProbe={status:'ok',error:null,detail:'Already connected',serverVersion:''};
      // When the database is already connected AND the members core table
      // exists, the system was configured before the wizard started (e.g.
      // via Docker env vars). Reuse the existing connection instead of
      // re-initialising with an empty password from the browser form.
      if((status.owner||{}).members_table_exists){
        ONBOARDING.form.dbUseExisting=true;
      }
    }
    // Populate owner step defaults from status
    const ownerStatus=status.owner||{};
    if(ownerStatus.owner_exists){
      ONBOARDING.form.skipOwner=true;
    }else{
      ONBOARDING.form.skipOwner=false;
    }
    ONBOARDING.form.ownerName='';
    ONBOARDING.form.ownerPassword='';
    ONBOARDING.form.ownerPasswordConfirm='';
    ONBOARDING.active=!status.completed;
    if(!ONBOARDING.active) return false;
    $('onboardingOverlay').style.display='flex';
    _renderOnboardingSteps();
    _renderOnboardingBody();
    return true;
  }catch(e){
    console.warn('onboarding status failed',e);
    return false;
  }
}

async function refreshOnboardingOAuthStatus(){
  // Lightweight status refresh called after OAuth success during the setup
  // step.  Only updates OAuth-relevant sections — does NOT reset form fields
  // (apiKey, baseUrl, etc.) and does NOT check status.completed (would hide
  // the wizard prematurely mid-flow).
  try{
    const status=await api('/api/onboarding/status');
    ONBOARDING.status.system=status.system;
    ONBOARDING.status.setup=status.setup;
    _renderOnboardingBody();
  }catch(e){
    console.warn('onboarding OAuth status refresh failed',e);
  }
}

function prevOnboardingStep(){
  if(ONBOARDING.step===0)return;
  ONBOARDING.step--;
  _renderOnboardingSteps();
  _renderOnboardingBody();
}

async function _saveOnboardingProviderSetup(){
  // Reset any prior decline decision — the flag only applies to THIS submission.
  // Without this, a stale decline from an earlier step would suppress the model
  // UI write on a later confirmed overwrite that actually persisted the model.
  ONBOARDING._declinedProviderOverwrite=false;
  const provider=(ONBOARDING.form.provider||'').trim();
  const model=(ONBOARDING.form.model||'').trim();
  const apiKey=(ONBOARDING.form.apiKey||'').trim();
  const baseUrl=(ONBOARDING.form.baseUrl||'').trim();
  const current=_getOnboardingCurrentSetup();
  const isUnchanged=current.provider===provider&&((current.model||'')===model)&&((current.base_url||'')===baseUrl);
  // Skip the POST when nothing changed.  We also skip when the provider is
  // unsupported/OAuth-based and already working — chat_ready may be false for
  // providers not in the quick-setup list (e.g. minimax-cn) even though they are
  // fully configured.  Posting in that case would either be a no-op (the server
  // just marks complete for unsupported providers) or could silently overwrite
  // config.yaml if the user accidentally changed the provider dropdown.
  const currentIsOauth=!!(ONBOARDING.status&&ONBOARDING.status.setup&&ONBOARDING.status.setup.current_is_oauth);
  if(isUnchanged && !apiKey && ((ONBOARDING.status.system||{}).chat_ready || currentIsOauth)) return;
  const body={provider,model};
  if(apiKey) body.api_key=apiKey;
  if(baseUrl) body.base_url=baseUrl;
  let status=await api('/api/onboarding/setup',{method:'POST',body:JSON.stringify(body)});
  // config.yaml already exists with real user configuration — the server
  // refuses to overwrite it without explicit consent.  Show a confirmation;
  // if the user declines, keep their existing setup and let the wizard finish
  // (declining means there's a valid config to keep).  Without this branch the
  // config_exists response was silently swallowed and the model/provider the
  // user just picked was never persisted.
  if(status&&status.error==='config_exists'&&status.requires_confirm){
    const ok=await _confirmOnboardingOverwrite();
    if(!ok){
      // Keep the existing config.yaml and let the wizard finish, but the chosen
      // model/provider was NOT persisted — flag it so _saveOnboardingDefaults
      // and _finishOnboarding don't surface an un-saved model in the UI.
      ONBOARDING._declinedProviderOverwrite=true;
      ONBOARDING.status=status;
      return;
    }
    status=await api('/api/onboarding/setup',{method:'POST',body:JSON.stringify(Object.assign({},body,{confirm_overwrite:true}))});
  }
  if(status&&status.error) throw new Error(status.message||status.error);
  ONBOARDING.status=status;
}

async function _confirmOnboardingOverwrite(){
  const title=_t('onboarding_confirm_overwrite_title')||'Overwrite existing configuration?';
  const message=_t('onboarding_confirm_overwrite_message')||'Intellect is already configured (config.yaml exists). Saving will overwrite the current model/provider settings. Continue?';
  const confirmLabel=_t('onboarding_confirm_overwrite_confirm')||'Overwrite';
  const cancelLabel=_t('onboarding_confirm_overwrite_cancel')||'Cancel';
  if(typeof showConfirmDialog==='function'){
    return !!await showConfirmDialog({title:title,message:message,confirmLabel:confirmLabel,cancelLabel:cancelLabel,danger:true,focusCancel:true});
  }
  if(typeof window!=='undefined'&&window.confirm) return !!window.confirm(message);
  // Fail-safe: with no dialog/confirm available we cannot ask for consent — do
  // NOT silently approve the destructive overwrite.
  return false;
}

async function _saveOnboardingDefaults(){
  const workspace=(ONBOARDING.form.workspace||'').trim();
  const model=(ONBOARDING.form.model||'').trim();
  if(!workspace) throw new Error(_t('onboarding_error_choose_workspace'));
  if(!model) throw new Error(_t('onboarding_error_choose_model'));
  const known=_getOnboardingWorkspaceChoices().some(ws=>ws.path===workspace);
  if(!known){
    await api('/api/workspaces/add',{method:'POST',body:JSON.stringify({path:workspace})});
  }
  // Model persisted by /api/onboarding/setup — no /api/default-model call needed here
  const saved=await api('/api/settings',{method:'POST',body:JSON.stringify({default_workspace:workspace})});
  // Only reflect the chosen model in the UI if it was actually persisted by
  // /api/onboarding/setup.  On a declined overwrite the existing config.yaml is
  // kept, so the form's model must NOT be written to localStorage / the dropdown.
  if(!ONBOARDING._declinedProviderOverwrite){
    try{localStorage.setItem('intellect-webui-model',model)}catch{}
    if($('modelSelect')) _applyModelToDropdown(model,$('modelSelect'));
  }
}

async function _finishOnboarding(){
  await _saveOnboardingProviderSetup();
  await _saveOnboardingDefaults();
  const done=await api('/api/onboarding/complete',{method:'POST',body:'{}'});
  if(done && done.ok===false){
    throw new Error(done.message||done.error||_t('onboarding_complete_failed')||'Failed to complete onboarding');
  }
  ONBOARDING.status=done;
  ONBOARDING.active=false;
  $('onboardingOverlay').style.display='none';
  showToast(_t('onboarding_complete'));
  // When the owner was just created in this wizard session, the first-run
  // window closes after complete_onboarding() invalidates the owner cache.
  // The user needs to log in with their new credentials — redirect to
  // /login with a short delay so the toast is visible.
  if(ONBOARDING._ownerJustCreated){
    ONBOARDING._ownerJustCreated=false;
    showToast(_t('onboarding_owner_created_login')||'Owner account created. Please log in.');
    setTimeout(()=>{
      if(typeof redirectToMemberLogin==='function') redirectToMemberLogin();
      else window.location.href='login';
    },1500);
    return;
  }
  // Refresh the model dropdown to pick up the provider + model just written
  // to config.yaml by _saveOnboardingProviderSetup.  The dropdown was hydrated
  // during boot BEFORE config.yaml existed, so its active_provider /
  // default_model are still the boot defaults.  Without this refresh,
  // window._defaultModel is stale and newSession() below picks the wrong model.
  if(typeof window._ensureModelDropdownReady==='function'){
    try{await window._ensureModelDropdownReady();}catch(e){console.warn('model dropdown refresh failed',e);}
  }
  // Belt-and-suspenders: set window._defaultModel directly from the form.
  // If the model catalog refresh above succeeded this is a no-op; if it failed
  // (e.g. network error) this at least points newSession() at the right model.
  const chosenModel=(ONBOARDING.form.model||'').trim();
  // Same decline guard as _saveOnboardingDefaults: a declined overwrite kept the
  // existing config, so point the default model at what was actually saved.
  if(chosenModel && !ONBOARDING._declinedProviderOverwrite) window._defaultModel=chosenModel;
  await loadWorkspaceList();
  if(typeof renderSessionList==='function') await renderSessionList();
  if(!S.session && typeof newSession==='function'){
    await newSession(true);
    await renderSessionList();
  }
}

async function skipOnboarding(){
  try{
    // Mark onboarding completed server-side without changing any config
    await api('/api/onboarding/complete',{method:'POST',body:'{}'});
    ONBOARDING.active=false;
    $('onboardingOverlay').style.display='none';
    showToast(_t('onboarding_skipped')||'Setup skipped');
  }catch(e){
    _setOnboardingNotice((e.message||String(e)),'warn');
  }
}

async function nextOnboardingStep(){
  try{
    if(ONBOARDING.steps[ONBOARDING.step]==='database'){
      // Collect form values from the database step UI
      if(ONBOARDING.form.dbMode==='dsn'){
        ONBOARDING.form.dbDsn=(($('onboardingDbDsn')||{}).value||ONBOARDING.form.dbDsn||'').trim();
      }else{
        ONBOARDING.form.dbHost=(($('onboardingDbHost')||{}).value||ONBOARDING.form.dbHost||'localhost').trim();
        ONBOARDING.form.dbPort=parseInt(($('onboardingDbPort')||{}).value)||ONBOARDING.form.dbPort||5432;
        ONBOARDING.form.dbDatabase=(($('onboardingDbDatabase')||{}).value||ONBOARDING.form.dbDatabase||'intellect').trim();
        ONBOARDING.form.dbUser=(($('onboardingDbUser')||{}).value||ONBOARDING.form.dbUser||'intellect').trim();
        ONBOARDING.form.dbPassword=(($('onboardingDbPassword')||{}).value||ONBOARDING.form.dbPassword||'').trim();
        ONBOARDING.form.dbSslMode=(($('onboardingDbSslMode')||{}).value||ONBOARDING.form.dbSslMode||'prefer').trim();
      }
      // If the user chose to skip, move on immediately
      if(ONBOARDING.form.skipDatabase){
        if(ONBOARDING.step===ONBOARDING.steps.length-1){
          await _finishOnboarding();
          return;
        }
        ONBOARDING.step++;
        _renderOnboardingSteps();
        _renderOnboardingBody();
        return;
      }
      // Require a successful connection test before proceeding
      if(ONBOARDING.dbProbe.status!=='ok'){
        throw new Error(_t('onboarding_db_test_required')||'Please test the database connection before continuing.');
      }
      // Run the schema init + OAuth seeding
      // When dbUseExisting is set, the server-side DSN (e.g. from Docker
      // env vars) already points to a live database with members tables —
      // skip re-initialisation so the empty browser-form password is never
      // sent to /api/onboarding/database/init.
      if(!ONBOARDING.form.dbUseExisting){
        _setOnboardingNotice(_t('onboarding_db_initializing')||'Initializing database schema...','info');
        const initResult=await _initOnboardingPgDatabase();
        ONBOARDING.form.dbInitResult=initResult;
        if(!initResult||!initResult.ok){
          throw new Error((initResult&&initResult.message)||_t('onboarding_db_init_failed')||'Database initialization failed.');
        }
      }
      // Reset skipDatabase so users can change their mind
      ONBOARDING.form.skipDatabase=false;
      // Refresh status so the owner step sees the live members_table_exists
      // state — the schema was just created by _initOnboardingPgDatabase.
      try{
        const fresh=await api('/api/onboarding/status');
        if(fresh&&fresh.owner) ONBOARDING.status.owner=fresh.owner;
        if(fresh&&fresh.database) ONBOARDING.status.database=fresh.database;
      }catch(e){ console.warn('onboarding status refresh failed',e); }
    }
    if(ONBOARDING.steps[ONBOARDING.step]==='setup'){
      ONBOARDING.form.provider=(($('onboardingProviderSelect')||{}).value||ONBOARDING.form.provider||'').trim();
      ONBOARDING.form.apiKey=(($('onboardingApiKeyInput')||{}).value||'').trim();
      ONBOARDING.form.baseUrl=(($('onboardingBaseUrlInput')||{}).value||ONBOARDING.form.baseUrl||'').trim();
      if(!ONBOARDING.form.provider) throw new Error(_t('onboarding_error_provider_required'));
      if(ONBOARDING.form.provider==='custom' && !ONBOARDING.form.baseUrl) throw new Error(_t('onboarding_error_base_url_required'));
      // For self-hosted providers (requires_base_url=True), gate Continue on a
      // successful probe of <base_url>/models — otherwise the wizard would
      // happily persist an unreachable URL and finish in 200ms with no
      // outbound HTTP, exactly the bug in #1499.  Run the probe synchronously
      // here, then check status; the probe is idempotent & cached on
      // (provider, baseUrl, apiKey) so this rarely triggers a second network
      // call when the user already saw a green banner.
      const cat=_getOnboardingSetupProvider(ONBOARDING.form.provider);
      if(cat&&cat.requires_base_url){
        if(!ONBOARDING.form.baseUrl) throw new Error(_t('onboarding_error_base_url_required'));
        await _runOnboardingProbe();
        if(ONBOARDING.probe.status!=='ok'){
          // Surface the same localized error string the inline banner shows.
          const msg=_onboardingProbeMessage(ONBOARDING.probe)||_t('onboarding_error_probe_failed')||'Could not reach the configured base URL.';
          throw new Error(msg);
        }
      }
    }
    if(ONBOARDING.steps[ONBOARDING.step]==='workspace'){
      ONBOARDING.form.workspace=(($('onboardingWorkspaceInput')||{}).value||ONBOARDING.form.workspace||'').trim();
      ONBOARDING.form.model=(($('onboardingModelInput')||{}).value||($('onboardingModelSelect')||{}).value||ONBOARDING.form.model||'').trim();
      if(!ONBOARDING.form.workspace) throw new Error(_t('onboarding_error_workspace_required'));
      if(!ONBOARDING.form.model) throw new Error(_t('onboarding_error_model_required'));
    }
    if(ONBOARDING.steps[ONBOARDING.step]==='owner'){
      // Collect form values
      ONBOARDING.form.ownerName=(($('onboardingOwnerName')||{}).value||ONBOARDING.form.ownerName||'').trim();
      ONBOARDING.form.ownerPassword=(($('onboardingOwnerPassword')||{}).value||'');
      ONBOARDING.form.ownerPasswordConfirm=(($('onboardingOwnerPasswordConfirm')||{}).value||'');

      // If the user chose to skip, move on
      if(ONBOARDING.form.skipOwner){
        if(ONBOARDING.step===ONBOARDING.steps.length-1){
          await _finishOnboarding();
          return;
        }
        ONBOARDING.step++;
        _renderOnboardingSteps();
        _renderOnboardingBody();
        return;
      }

      // If owner already exists, nothing to do — just proceed
      const ownerStatus=((ONBOARDING.status||{}).owner)||{};
      if(ownerStatus.owner_exists){
        // Already set — proceed
      }else if(ownerStatus.members_table_exists){
        // Validate input
        if(!ONBOARDING.form.ownerName) throw new Error(_t('onboarding_owner_name_required')||'Display name is required');
        if(ONBOARDING.form.ownerPassword.length<8) throw new Error(_t('onboarding_owner_password_min_length')||'Password must be at least 8 characters');
        if(ONBOARDING.form.ownerPassword!==ONBOARDING.form.ownerPasswordConfirm) throw new Error(_t('onboarding_owner_password_mismatch')||'Passwords do not match');

        // Create the owner
        _setOnboardingNotice(_t('onboarding_owner_creating')||'Creating owner account…','info');
        let result=null;
        const maxRetries=3;
        for(let attempt=0;attempt<maxRetries;attempt++){
          result=await api('/api/onboarding/create-owner',{
            method:'POST',
            body:JSON.stringify({
              display_name:ONBOARDING.form.ownerName,
              password:ONBOARDING.form.ownerPassword,
              password_confirm:ONBOARDING.form.ownerPasswordConfirm,
            })
          });
          if(result&&result.ok) break;
          // When the DB connection pool is cold (right after server startup),
          // the server returns error:'database_unavailable'.  Auto-retry with
          // a short backoff instead of showing the error immediately.
          if(result&&result.error==='database_unavailable'&&attempt<maxRetries-1){
            _setOnboardingNotice(
              _t('onboarding_owner_retrying')||'Database is warming up, retrying…',
              'info'
            );
            await new Promise(r=>setTimeout(r,2000*(attempt+1)));
            continue;
          }
          break;
        }
        if(!result||!result.ok){
          throw new Error((result&&result.message)||_t('onboarding_db_init_failed')||'Failed to create owner account');
        }
        // Remember that we created the owner so _finishOnboarding()
        // can redirect to login instead of calling newSession()
        // (the first-run window will close after complete_onboarding).
        // Set BEFORE the status refresh so the flag survives even if
        // the status call fails (network error, timeout, etc.).
        ONBOARDING._ownerJustCreated=true;
        // Refresh status so owner_exists is now true
        try{
          ONBOARDING.status=await api('/api/onboarding/status');
        }catch(e){
          console.warn('onboarding status refresh after owner creation failed',e);
        }
      }else{
        // No members table — can't create owner
        throw new Error(_t('onboarding_owner_no_members_table')||'Cannot create owner: database tables not initialized. Go back to the Database step or skip.');
      }
    }
    if(ONBOARDING.step===ONBOARDING.steps.length-1){
      await _finishOnboarding();
      return;
    }
    ONBOARDING.step++;
    _renderOnboardingSteps();
    _renderOnboardingBody();
  }catch(e){
    _setOnboardingNotice(e.message||String(e),'warn');
  }
}

/* ── Codex OAuth device-code flow ── */
let _codexOAuthPollTimer=null;
let _codexOAuthFlowId=null;

function _clearCodexOAuthPoll(){
  if(_codexOAuthPollTimer){clearTimeout(_codexOAuthPollTimer);_codexOAuthPollTimer=null;}
}

function _setCodexOAuthButton(enabled){
  const btn=$('codexOAuthBtn');
  if(btn){btn.disabled=!enabled;btn.textContent=enabled?_t('oauth_login_codex'):'...';}
}

async function copyCodexOAuthCode(code){
  try{
    await navigator.clipboard.writeText(code||'');
    showToast(_t('code_copied_toast')||'Code copied');
  }catch(e){
    showToast(code||'');
  }
}

async function cancelCodexOAuth(){
  const flowDiv=$('codexOAuthFlow');
  const flowId=_codexOAuthFlowId;
  _clearCodexOAuthPoll();
  _codexOAuthFlowId=null;
  if(flowId){
    try{await api('/api/onboarding/oauth/cancel',{method:'POST',body:JSON.stringify({flow_id:flowId})});}catch(e){}
  }
  _setCodexOAuthButton(true);
  if(flowDiv){
    flowDiv.innerHTML=`<div class="onboarding-oauth-card"><div class="onboarding-oauth-icon">⏹</div><div><strong>${_t('oauth_codex_cancelled')||'OAuth login cancelled'}</strong><p style="margin-top:6px;color:var(--muted);font-size:13px">${_t('onboarding_oauth_anthropic_cancelled_detail')||'Start again whenever you\'re ready.'}</p></div></div>`;
  }
}

function _renderCodexOAuthTerminal(status,message){
  const flowDiv=$('codexOAuthFlow');
  if(!flowDiv)return;
  const ok=status==='success';
  const icon=ok?'✅':status==='expired'?'⌛':status==='cancelled'?'⏹':'❌';
  const title=ok?_t('oauth_codex_success'):(status==='expired'?_t('oauth_codex_expired'):(status==='cancelled'?(_t('oauth_codex_cancelled')||'OAuth login cancelled'):_t('oauth_codex_error')));
  flowDiv.innerHTML=`
    <div class="onboarding-oauth-card ${ok?'onboarding-oauth-ready':''}" ${ok?'':'style="border-color:var(--error,#e55)"'}>
      <div class="onboarding-oauth-icon">${icon}</div>
      <div><strong>${title}</strong><p style="margin-top:6px;color:var(--muted);font-size:13px">${esc(message||'')}</p></div>
    </div>`;
}

async function _pollCodexOAuth(){
  const flowId=_codexOAuthFlowId;
  if(!flowId)return;
  try{
    const resp=await api('/api/onboarding/oauth/poll?flow_id='+encodeURIComponent(flowId));
    const status=(resp&&resp.status)||'error';
    if(status==='pending'){
      _codexOAuthPollTimer=setTimeout(_pollCodexOAuth,3000);
      return;
    }
    _clearCodexOAuthPoll();
    _codexOAuthFlowId=null;
    _setCodexOAuthButton(true);
    if(status==='success'){
      _renderCodexOAuthTerminal('success','Credentials saved to the Intellect credential pool. Refreshing provider status…');
      showToast(_t('oauth_codex_success'));
      try{await refreshOnboardingOAuthStatus();}catch(e){}
    }else if(status==='expired'){
      _renderCodexOAuthTerminal('expired','The code expired. Start a new login flow to try again.');
    }else if(status==='cancelled'){
      _renderCodexOAuthTerminal('cancelled','The login flow was cancelled.');
    }else{
      _renderCodexOAuthTerminal('error',(resp&&resp.error)||'OAuth login failed. Please try again.');
    }
  }catch(e){
    _clearCodexOAuthPoll();
    _codexOAuthFlowId=null;
    _setCodexOAuthButton(true);
    _renderCodexOAuthTerminal('error',(e&&e.message)||String(e));
  }
}

async function startCodexOAuth(){
  const flowDiv=$('codexOAuthFlow');
  if(!flowDiv)return;
  _clearCodexOAuthPoll();
  _codexOAuthFlowId=null;
  _setCodexOAuthButton(false);
  flowDiv.style.display='block';
  flowDiv.innerHTML=`<div class="onboarding-oauth-card onboarding-oauth-pending"><div class="onboarding-oauth-icon">⏳</div><div><strong>${_t('oauth_codex_polling')}</strong><p>Starting device-code flow…</p></div></div>`;
  try{
    const resp=await api('/api/onboarding/oauth/start',{method:'POST',body:JSON.stringify({provider:'openai-codex'})});
    if(resp.error) throw new Error(resp.error);
    const{flow_id,user_code,verification_uri}=resp;
    if(!flow_id||!user_code||!verification_uri) throw new Error('Invalid OAuth response');
    _codexOAuthFlowId=flow_id;
    flowDiv.innerHTML=`
      <div class="onboarding-oauth-card onboarding-oauth-pending">
        <div class="onboarding-oauth-icon">📋</div>
        <div style="flex:1">
          <strong>${_t('oauth_codex_step1')}</strong>
          <p><a href="${esc(verification_uri)}" target="_blank" rel="noopener" style="color:var(--accent);word-break:break-all">${esc(verification_uri)}</a></p>
          <p style="margin-top:8px"><strong>${_t('oauth_codex_step2')}</strong></p>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:4px">
            <code style="display:inline-block;font-size:18px;letter-spacing:0.1em;background:rgba(255,255,255,.08);padding:6px 14px;border-radius:8px;user-select:all">${esc(user_code)}</code>
            <button class="sm-btn" type="button" onclick="copyCodexOAuthCode('${esc(user_code)}')">Copy code</button>
            <button class="sm-btn" type="button" onclick="cancelCodexOAuth()">Cancel</button>
          </div>
          <p style="margin-top:8px;color:var(--muted);font-size:13px">${_t('oauth_codex_polling')}</p>
        </div>
      </div>`;
    _codexOAuthPollTimer=setTimeout(_pollCodexOAuth,Math.max(1000,Number(resp.poll_interval_seconds||3)*1000));
  }catch(e){
    _clearCodexOAuthPoll();
    _codexOAuthFlowId=null;
    _renderCodexOAuthTerminal('error',(e&&e.message)||String(e));
    _setCodexOAuthButton(true);
  }
}

/* ── Anthropic / Claude Code credential-link flow ── */
let _anthropicOAuthPollTimer=null;
let _anthropicOAuthFlowId=null;

function _clearAnthropicOAuthPoll(){
  if(_anthropicOAuthPollTimer){clearTimeout(_anthropicOAuthPollTimer);_anthropicOAuthPollTimer=null;}
}

function _setAnthropicOAuthButton(enabled){
  const btn=$('anthropicOAuthBtn');
  if(btn){btn.disabled=!enabled;btn.textContent=enabled?(_t('onboarding_oauth_anthropic_button')||'Login with Claude Code'):'...';}
}

async function cancelAnthropicOAuth(){
  const flowDiv=$('anthropicOAuthFlow');
  const flowId=_anthropicOAuthFlowId;
  _clearAnthropicOAuthPoll();
  _anthropicOAuthFlowId=null;
  if(flowId){
    try{await api('/api/onboarding/oauth/cancel',{method:'POST',body:JSON.stringify({flow_id:flowId,provider:'anthropic'})});}catch(e){}
  }
  _setAnthropicOAuthButton(true);
  if(flowDiv){
    flowDiv.innerHTML=`<div class="onboarding-oauth-card"><div class="onboarding-oauth-icon">⏹</div><div><strong>${_t('onboarding_oauth_anthropic_cancelled')||'Claude Code OAuth cancelled'}</strong><p style="margin-top:6px;color:var(--muted);font-size:13px">${_t('onboarding_oauth_anthropic_cancelled_detail')||'Start again whenever you\'re ready.'}</p></div></div>`;
  }
}

function _renderAnthropicOAuthTerminal(status,message){
  const flowDiv=$('anthropicOAuthFlow');
  if(!flowDiv)return;
  const ok=status==='success';
  const icon=ok?'✅':status==='expired'?'⌛':status==='cancelled'?'⏹':'❌';
  const title=ok?(_t('onboarding_oauth_anthropic_linked')||'Claude Code OAuth linked'):(status==='expired'?(_t('onboarding_oauth_anthropic_expired')||'Claude Code polling expired'):(status==='cancelled'?_t('onboarding_oauth_anthropic_cancelled')||'Claude Code OAuth cancelled':(_t('onboarding_oauth_anthropic_failed')||'Claude Code OAuth failed')));
  flowDiv.style.display='block';
  flowDiv.innerHTML=`
    <div class="onboarding-oauth-card ${ok?'onboarding-oauth-ready':''}" ${ok?'':'style="border-color:var(--error,#e55)"'}>
      <div class="onboarding-oauth-icon">${icon}</div>
      <div><strong>${title}</strong><p style="margin-top:6px;color:var(--muted);font-size:13px">${esc(message||'')}</p></div>
    </div>`;
}

async function _pollAnthropicOAuth(){
  const flowId=_anthropicOAuthFlowId;
  if(!flowId)return;
  try{
    const resp=await api('/api/onboarding/oauth/poll?flow_id='+encodeURIComponent(flowId));
    const status=(resp&&resp.status)||'error';
    if(status==='pending'){
      _anthropicOAuthPollTimer=setTimeout(_pollAnthropicOAuth,3000);
      return;
    }
    _clearAnthropicOAuthPoll();
    _anthropicOAuthFlowId=null;
    _setAnthropicOAuthButton(true);
    if(status==='success'){
      _renderAnthropicOAuthTerminal('success','Intellect is now linked to Claude Code credentials. Refreshing provider status…');
      showToast(_t('onboarding_oauth_anthropic_linked')||'Claude Code OAuth linked');
      try{await refreshOnboardingOAuthStatus();}catch(e){}
    }else if(status==='expired'){
      _renderAnthropicOAuthTerminal('expired',_t('onboarding_oauth_anthropic_expired_detail')||'Claude Code credentials were not detected before this flow expired. Start a new flow to try again.');
    }else if(status==='cancelled'){
      _renderAnthropicOAuthTerminal('cancelled','The login flow was cancelled.');
    }else{
      _renderAnthropicOAuthTerminal('error',(resp&&resp.error)||_t('onboarding_oauth_anthropic_error_detail')||'Claude Code OAuth linking failed. Please try again.');
    }
  }catch(e){
    _clearAnthropicOAuthPoll();
    _anthropicOAuthFlowId=null;
    _setAnthropicOAuthButton(true);
    _renderAnthropicOAuthTerminal('error',(e&&e.message)||String(e));
  }
}

async function startAnthropicOAuth(){
  const flowDiv=$('anthropicOAuthFlow');
  if(!flowDiv)return;
  _clearAnthropicOAuthPoll();
  _anthropicOAuthFlowId=null;
  _setAnthropicOAuthButton(false);
  flowDiv.style.display='block';
  flowDiv.innerHTML=`<div class="onboarding-oauth-card onboarding-oauth-pending"><div class="onboarding-oauth-icon">⏳</div><div><strong>${_t('onboarding_oauth_anthropic_checking')||'Checking Claude Code credentials…'}</strong><p>${_t('onboarding_oauth_anthropic_checking_detail')||'Intellect is checking for existing Claude Code OAuth credentials on this server.'}</p></div></div>`;
  try{
    const resp=await api('/api/onboarding/oauth/start',{method:'POST',body:JSON.stringify({provider:'anthropic'})});
    if(resp.error) throw new Error(resp.error);
    const{flow_id,status,action_required}=resp;
    if(!flow_id) throw new Error('Invalid OAuth response');
    _anthropicOAuthFlowId=flow_id;
    if(status==='success'){
      _clearAnthropicOAuthPoll();
      _anthropicOAuthFlowId=null;
      _setAnthropicOAuthButton(true);
      _renderAnthropicOAuthTerminal('success','Intellect is now linked to Claude Code credentials. Refreshing provider status…');
      showToast(_t('onboarding_oauth_anthropic_linked')||'Claude Code OAuth linked');
      try{await refreshOnboardingOAuthStatus();}catch(e){}
      return;
    }
    flowDiv.innerHTML=`
      <div class="onboarding-oauth-card onboarding-oauth-pending">
        <div class="onboarding-oauth-icon">🖥️</div>
        <div style="flex:1">
          <strong>${_t('onboarding_oauth_anthropic_polling_title')||'Complete Claude Code login on this host'}</strong>
          <p style="margin-top:6px">${esc(action_required||"Run 'claude setup-token' on the server, then return here. Intellect will detect the credential automatically.")}</p>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:10px">
            <code style="display:inline-block;background:rgba(255,255,255,.08);padding:6px 10px;border-radius:8px;user-select:all">claude setup-token</code>
            <button class="sm-btn" type="button" onclick="cancelAnthropicOAuth()">Cancel</button>
          </div>
          <p style="margin-top:8px;color:var(--muted);font-size:13px">${_t('onboarding_oauth_anthropic_polling_waiting')||'Waiting for Claude Code credentials...'}</p>
        </div>
      </div>`;
    _anthropicOAuthPollTimer=setTimeout(_pollAnthropicOAuth,Math.max(1000,Number(resp.poll_interval_seconds||3)*1000));
  }catch(e){
    _clearAnthropicOAuthPoll();
    _anthropicOAuthFlowId=null;
    _renderAnthropicOAuthTerminal('error',(e&&e.message)||String(e));
    _setAnthropicOAuthButton(true);
  }
}

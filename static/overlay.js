(() => {
  'use strict';

  const composition=document.getElementById('composition');
  const orb=document.getElementById('orb');
  const query=new URLSearchParams(location.search);
  const preview=query.get('preview')==='1';
  const studio=preview && query.get('studio')==='1';
  const edit=query.get('edit')==='1';
  let demoActive=preview && query.get('demo')==='1';
  const modeOverride=query.get('mode');
  const themeParam=(query.get('theme')||'').trim();
  const token=query.get('window');
  const desktop=/^[a-f0-9]{18}$/.test(token||'') && ['desktop','floating','fullscreen'].includes(modeOverride);
  const isWidget=(modeOverride==='desktop'||modeOverride==='floating');
  const wallpaper=modeOverride==='wallpaper';
  // The editor opened as an ordinary page: nothing to drag until a track plays, so say where to go.
  const standaloneHint=edit && !desktop && !wallpaper && window.parent===window
    ? document.getElementById('standalone-edit-hint') : null;
  const EDITOR_KEYS=['editorGrid','editorGridSize','editorGuides','editorSafeGuide','editorSnap','editorLabels'];
  const TEXT_STYLE_KEYS=[
    'textScale','titleScale','artistScale','lineHeight','letterSpacing','gap','textPadding',
    'font','fontWeight','textAlign','textValign','textWrap','textMaxLines','textTransform',
    'trackLayout','text','accent','textShadow','gradientText','marquee','showCover','showArtist','hideDetails',
  ];
  const TITLE_REBUILD_KEYS=['showCover','showArtist','hideDetails','marquee','textWrap','textAnimation'];

  // A source with ?theme=X edits that theme, not the layout shared by the other sources.
  let themeSave=Promise.resolve();
  function saveThemeLayout(updates){
    themeSave=themeSave.then(async()=>{
      const config=await (await fetch('/api/visual',{cache:'no-store'})).json();
      const theme=config.themes?.[themeParam];
      if(!theme)return;
      const value={...theme,...updates};
      for(const k of ['placements','itemScales','itemBoxes']){
        if(updates[k])value[k]={...(theme[k]||{}),...updates[k]};
      }
      await fetch('/api/visual',{
        method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({theme_upsert:{name:themeParam,value}}),
      });
    }).catch(()=>{});
  }

  function persistLayoutPatch(patch){
    if(preview){
      previewDraftTheme={...(previewDraftTheme||settings?.theme||{}),...patch};
    }
    if(settings?.theme){
      settings={...settings,theme:{...settings.theme,...patch}};
      if(TITLE_REBUILD_KEYS.some(k=>Object.hasOwn(patch,k))){
        applyDemoDisplay();
      }
    }
    if(preview && parent!==window){
      parent.postMessage({type:'hearshape-layout',surface:isWidget?'widget':'obs',patch},location.origin);
      return;
    }
    const body={};
    const editorUpdates={};
    for(const k of EDITOR_KEYS){
      if(Object.hasOwn(patch,k))editorUpdates[k]=patch[k];
    }
    if(isWidget){
      const wPatch={};
      if(patch.placements){
        widgetState={...widgetState,placements:patch.placements};
        wPatch.placements=patch.placements;
      }
      if(patch.itemScales){
        widgetState={...widgetState,itemScales:patch.itemScales};
        wPatch.itemScales=patch.itemScales;
      }
      if(patch.itemBoxes){
        widgetState={...widgetState,itemBoxes:patch.itemBoxes};
        wPatch.itemBoxes=patch.itemBoxes;
      }
      if(patch.lockedItems){
        widgetState={...widgetState,lockedItems:patch.lockedItems};
        wPatch.lockedItems=patch.lockedItems;
      }
      const tsPatch={};
      for(const k of TEXT_STYLE_KEYS){
        if(Object.hasOwn(patch,k))tsPatch[k]=patch[k];
      }
      if(Object.keys(tsPatch).length){
        widgetState={...widgetState,textStyle:{...(widgetState.textStyle||{}),...tsPatch}};
        wPatch.textStyle=tsPatch;
      }
      if(Object.keys(wPatch).length)body.widget_patch=wPatch;
      if(Object.keys(editorUpdates).length){
        body.overlay_patch=editorUpdates;
      }
    }else{
      const overlayUpdates={...editorUpdates};
      for(const k of ['x','y','anchor','freeDragged','placements','itemScales','itemBoxes','lockedItems','safe',...TEXT_STYLE_KEYS]){
        if(Object.hasOwn(patch,k))overlayUpdates[k]=patch[k];
      }
      if(themeParam && settings?.themeStatus!=='missing'){
        const layoutKeys=Object.keys(overlayUpdates).filter(k=>!EDITOR_KEYS.includes(k));
        if(layoutKeys.length)saveThemeLayout(Object.fromEntries(layoutKeys.map(k=>[k,overlayUpdates[k]])));
        if(Object.keys(editorUpdates).length)body.overlay_patch=editorUpdates;
      }else if(Object.keys(overlayUpdates).length){
        body.overlay_patch=overlayUpdates;
      }
    }
    if(!Object.keys(body).length)return;
    fetch('/api/visual',{
      method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(body),
    }).catch(()=>{});
  }

  const layout=new window.HearShapeOverlayLayout(composition,edit,{
    onPatch:persistLayoutPatch,
    onSelectionChange:info=>{
      if(preview && parent!==window){
        parent.postMessage({type:'hearshape-studio-state',surface:isWidget?'widget':'obs',...info},location.origin);
      }
    },
    onEditToggle:active=>{
      const editBtn=document.getElementById('widget-edit');
      if(editBtn)editBtn.setAttribute('aria-pressed',String(Boolean(active)));
      const editItem=document.querySelector('#widget-menu [data-cmd="toggle_edit"]');
      if(editItem)editItem.textContent=active?'Выйти из редактора':'Редактор размещения';
    },
  });
  const titles=new window.HearShapeOverlayTitles(document.getElementById('track'),document.getElementById('lyrics'));
  const visualizer=new window.HearShapeVisualizer(document.getElementById('gl'),document.getElementById('effects'));
  let settings,previewDraftTheme=null,lastAudio=0,connectedAt=performance.now(),socket,reconnect,stopTimer,demoTimer=null,demoStart=0,retry=350,wsFailures=0;
  let widgetState={variant:'orb',background:'transparent',bgColor:'#0b0e1a',bgOpacity:.72,opacity:1,showBorder:false,trackCardBg:false,pinned:modeOverride==='floating',clickThrough:false,compact:false};

  function applyWidgetBackground(w){
    const mode=['transparent','glass','custom'].includes(w?.background)?w.background:'transparent';
    const rawAlpha=Number.isFinite(Number(w?.bgOpacity))?Number(w.bgOpacity):.72;
    const alpha=Math.max(0,Math.min(1,rawAlpha));
    // Ensure trackCardBg & glass/custom still have a subtle visible alpha if user never raised bgOpacity from 0
    const effectiveBgAlpha=(mode==='glass'||mode==='custom')?(alpha<0.02?0.72:alpha):alpha;
    const effectiveCardAlpha=w?.trackCardBg?(alpha<0.02?0.72:alpha):alpha;
    const widgetAlpha=Math.max(0.15,Math.min(1,Number.isFinite(Number(w?.opacity))?Number(w.opacity):1));
    const hex=/^#[0-9a-fA-F]{6}$/.test(w?.bgColor||'')?w.bgColor:'#0b0e1a';
    const r=parseInt(hex.slice(1,3),16),g=parseInt(hex.slice(3,5),16),b=parseInt(hex.slice(5,7),16);
    composition.dataset.widgetBg=mode;
    composition.dataset.widgetBorder=String(Boolean(w?.showBorder));
    composition.dataset.trackCard=String(Boolean(w?.trackCardBg));
    composition.style.setProperty('--widget-bg-alpha',String(effectiveBgAlpha));
    composition.style.setProperty('--widget-card-alpha',String(effectiveCardAlpha));
    composition.style.setProperty('--widget-opacity',String(widgetAlpha));
    composition.style.setProperty('--widget-bg-rgba',`rgba(${r},${g},${b},${effectiveBgAlpha})`);
    syncWidgetEditorControls(w);
  }

  function syncWidgetEditorControls(w){
    const bar=document.getElementById('editor-bar');
    if(!bar)return;
    const wTab=bar.querySelector('button[data-editor-tab="widget"]');
    if(wTab)wTab.hidden=!isWidget;
    if(!isWidget || !w)return;
    const bgSel=bar.querySelector('select[data-widget-style="background"]');
    if(bgSel && document.activeElement!==bgSel)bgSel.value=w.background||'transparent';
    const varSel=bar.querySelector('select[data-widget-style="variant"]');
    if(varSel && document.activeElement!==varSel)varSel.value=w.variant||'orb';
    const colInp=bar.querySelector('input[data-widget-style="bgColor"]');
    if(colInp && document.activeElement!==colInp && /^#[0-9a-fA-F]{6}$/.test(w.bgColor||''))colInp.value=w.bgColor;
    const cardBtn=bar.querySelector('button[data-widget-toggle="trackCardBg"]');
    if(cardBtn)cardBtn.setAttribute('aria-pressed',String(Boolean(w.trackCardBg)));
    const borderBtn=bar.querySelector('button[data-widget-toggle="showBorder"]');
    if(borderBtn)borderBtn.setAttribute('aria-pressed',String(Boolean(w.showBorder)));
    const bgOp=bar.querySelector('input[data-widget-num="bgOpacity"]');
    if(bgOp && document.activeElement!==bgOp)bgOp.value=String(Math.round((Number.isFinite(Number(w.bgOpacity))?Number(w.bgOpacity):.72)*100));
    const wOp=bar.querySelector('input[data-widget-num="opacity"]');
    if(wOp && document.activeElement!==wOp)wOp.value=String(Math.round((Number.isFinite(Number(w.opacity))?Number(w.opacity):1)*100));
  }

  const DEMO_TRACK={
    title:'Midnight Echoes',
    version:'Live Session',
    artist:'Aether & Kora',
    cover:'',
    demoCover:true,
    genre:'Synthwave',
    effects:['Slowed','Reverb'],
  };
  const DEMO_LYRICS=[
    [0.0,'City lights dissolve across the midnight glass'],
    [4.0,'Low frequencies echo through the neon rain'],
    [8.0,'Every pulse remembers where the rhythm began'],
    [12.0,'Drifting slowly into the horizon'],
  ];

  function buildDemoAudioFrame(elapsedSec){
    const bpm=120, beatPeriod=60/bpm;
    const beatPos=(elapsedSec%beatPeriod)/beatPeriod;
    const barBeat=Math.floor(elapsedSec/beatPeriod)%4;
    const kick=Math.exp(-beatPos*11.0);
    const snare=(barBeat===1||barBeat===3)?Math.exp(-beatPos*14.0):0;
    const hat=Math.exp(-((beatPos*2)%1)*16.0)*0.45;
    const phrase=0.5+0.5*Math.sin(elapsedSec*0.55);
    const melody=0.5+0.5*Math.sin(elapsedSec*1.35+0.6);
    const onset=Math.min(1,Math.max(kick,snare)*0.95);
    const sub=Math.min(1,0.22+0.72*kick);
    const bass=Math.min(1,0.26+0.64*kick+0.12*phrase);
    const mid=Math.min(1,0.24+0.36*snare+0.26*melody);
    const high=Math.min(1,0.16+0.44*hat+0.22*phrase);
    const bins=[];
    const wave=[];
    for(let i=0;i<48;i++){
      const t=i/47;
      const lowW=Math.exp(-t*5.5)*bass;
      const midW=Math.exp(-Math.pow((t-0.42)/0.22,2))*mid;
      const hiW=Math.exp(-Math.pow((t-0.82)/0.20,2))*high;
      const ripple=0.06*(0.5+0.5*Math.sin(elapsedSec*5.2+i*0.55));
      bins.push(Number(Math.min(1,Math.max(0,lowW+midW+hiW+ripple)).toFixed(3)));
      wave.push(Number((0.55*Math.sin(elapsedSec*9+i*0.38)*bass+0.25*Math.sin(elapsedSec*21+i*0.9)*mid).toFixed(3)));
    }
    return {
      silent:false,
      rms:Number(Math.min(1,0.34+0.42*kick+0.18*snare+0.12*phrase).toFixed(3)),
      sub:Number(sub.toFixed(3)),
      bass:Number(bass.toFixed(3)),
      low_mids:Number(Math.min(1,0.28+0.34*bass+0.18*melody).toFixed(3)),
      mid:Number(mid.toFixed(3)),
      high:Number(high.toFixed(3)),
      centroid:Number((0.36+0.28*phrase+0.16*snare).toFixed(3)),
      tonality:0.78,
      chroma:Number((0.5+0.45*Math.sin(elapsedSec*0.42)).toFixed(3)),
      rhythm:0.82,
      percussive:Number(Math.min(1,0.35+0.55*onset).toFixed(3)),
      tempo:0.65,
      dynamic:Number((0.35+0.45*onset).toFixed(3)),
      build:Number((0.25+0.55*phrase).toFixed(3)),
      peak:Number((0.3+0.6*kick).toFixed(3)),
      release:Number((0.15+0.3*(1-phrase)).toFixed(3)),
      reprise:Number((0.2+0.4*melody).toFixed(3)),
      onset:Number(onset.toFixed(3)),
      beat:Number(kick.toFixed(3)),
      kick:Number(kick.toFixed(3)),
      snare:Number(snare.toFixed(3)),
      snareBand:Number(snare.toFixed(3)),
      hat:Number(hat.toFixed(3)),
      hatBand:Number(hat.toFixed(3)),
      transient:Number(onset.toFixed(3)),
      flux:Number((0.22+0.5*onset).toFixed(3)),
      complexity:0.54,
      ambience:Number((0.38+0.32*phrase).toFixed(3)),
      width:0.56,
      pan:Number((0.32*Math.sin(elapsedSec*0.8)).toFixed(3)),
      bassline:Number(bass.toFixed(3)),
      melody:Number(melody.toFixed(3)),
      harmony:Number(phrase.toFixed(3)),
      beatPhase:Number(beatPos.toFixed(3)),
      bins,
      wave,
      scene:{vocal:0.35,air:0.28,water:0,grit:0.12,reverb:0.42,synth:0.65},
    };
  }

  function applyDemoDisplay(){
    if(!settings)return;
    const theme=settings.theme;
    const effectiveTrack=demoActive?(settings.track||DEMO_TRACK):settings.track;
    const effectiveLyrics=demoActive?(settings.lyrics?.length?settings.lyrics:DEMO_LYRICS):settings.lyrics;
    visualizer.setTrack(effectiveTrack);
    titles.show(effectiveTrack,theme);
    titles.updateLyrics(effectiveLyrics,theme);
    if(demoActive && theme.mode==='lyrics'){
      titles.setClock({at:((performance.now()-demoStart)/1000)%16,playing:true});
    }else if(!demoActive && !settings.lyrics?.length){
      titles.setClock(null);
    }
    visibility();
  }

  function setDemoMode(enabled){
    if(!preview)return;
    demoActive=Boolean(enabled);
    if(demoActive){
      demoStart=performance.now();
      if(!demoTimer){
        demoTimer=setInterval(()=>{
          const elapsed=(performance.now()-demoStart)/1000;
          lastAudio=performance.now();
          visualizer.ingestVizFrame(buildDemoAudioFrame(elapsed));
          if(settings?.theme?.mode==='lyrics'){
            titles.setClock({at:elapsed%16,playing:true});
          }
        },33);
      }
    }else{
      if(demoTimer){clearInterval(demoTimer);demoTimer=null;}
      visualizer.disconnectAudio();
    }
    applyDemoDisplay();
  }

  if(preview){
    document.body.dataset.preview='true';
    if(studio)document.body.dataset.studio='true';
    addEventListener('message',event=>{
      if(event.origin!==location.origin)return;
      if(event.data?.type==='hearshape-demo'){
        setDemoMode(Boolean(event.data.enabled));
      }else if(event.data?.type==='hearshape-edit'){
        document.body.dataset.studio=event.data.studio?'true':'false';
        layout.setEditable(Boolean(event.data.enabled));
      }else if(event.data?.type==='hearshape-preview-scale'){
        layout.setPreviewScale?.(event.data.scale);
      }else if(event.data?.type==='hearshape-studio-cmd'){
        const {cmd,id,multi,mode:alignMode,x,y,w,h,scale,key,val}=event.data;
        if(cmd==='select')layout.selectItem(id,{multi:Boolean(multi)});
        else if(cmd==='toggle-lock')layout.toggleLock(id||layout.selectedId);
        else if(cmd==='align')layout.alignSelection(alignMode);
        else if(cmd==='undo')layout.undo();
        else if(cmd==='redo')layout.redo();
        else if(cmd==='move')layout.moveItem(id||layout.selectedId,Number(x),Number(y));
        else if(cmd==='resize-box')layout.resizeBox(id||layout.selectedId,Number(w),Number(h));
        else if(cmd==='scale')layout.scaleItem(id||layout.selectedId,Number(scale));
        else if(cmd==='patch' && event.data.patch && typeof event.data.patch==='object')layout.output(event.data.patch);
        else if(cmd==='editor-opt' && key)layout.output({[key]:val},{recordUndo:false});
        else if(cmd==='reset-item'){
          const tid=id||layout.selectedId;
          layout.output({
            placements:{...(layout.state?.placements||{}),[tid]:{x:0,y:0}},
            itemScales:{...(layout.state?.itemScales||{}),[tid]:1},
            itemBoxes:{...(layout.state?.itemBoxes||{}),[tid]:{w:0,h:0}},
          });
        }
      }else if(event.data?.type==='hearshape-preview-theme'){
        const nextTheme=event.data.theme;
        if(nextTheme && typeof nextTheme==='object'){
          previewDraftTheme=nextTheme;
          if(settings){
            const merged={...settings,theme:{...settings.theme,...nextTheme}};
            update(merged,{fromDraft:true});
          }
        }else{
          previewDraftTheme=null;
          if(lastServerData)update(lastServerData);
        }
      }
    });
  }

  if(desktop){
    // Native WebView2 host owns its own Win32 window title; keep document.title clean!
    document.title=window.chrome?.webview?'HearShape':('HearShape '+token);
    document.body.dataset.surface=modeOverride;
    const toolbar=document.getElementById('window-toolbar');
    const menu=document.getElementById('widget-menu');
    const resizeHandles=document.getElementById('widget-resize-handles');
    const pinBtn=document.getElementById('widget-pin');
    const variantBtn=document.getElementById('widget-variant');
    const editBtn=document.getElementById('widget-edit');
    const closeBtn=document.getElementById('window-close');

    const command=(name,extra={})=>fetch('/api/visual/window',{
      method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({ticket:token,command:name,...extra}),
    }).then(r=>{
      if(name==='close' && !r.ok)window.close();
      return r.json().catch(()=>({}));
    }).then(res=>{
      if(res && res.widget){
        widgetState={...widgetState,...res.widget};
        syncWidgetChrome();
      }
      return res;
    }).catch(()=>{
      if(name==='close')window.close();
    });

    function overlayLang(){
      const i18n=window.HearShapeI18n;
      if(!i18n)return 'ru';
      if(isWidget)return i18n.normalizeLocale(settings?.appLang||i18n.getLang(),'ru');
      return i18n.resolveViewerLang(settings?.theme?.viewerLang||settings?.viewerLang, settings?.appLang||i18n.getLang());
    }
    function ot(key,vars){
      return window.HearShapeI18n ? window.HearShapeI18n.t(key,vars,overlayLang()) : key;
    }

    function syncWidgetChrome(){
      composition.dataset.widgetVariant=widgetState.variant||'orb';
      applyWidgetBackground(widgetState);
      if(pinBtn){
        pinBtn.setAttribute('aria-pressed',String(Boolean(widgetState.pinned)));
        pinBtn.title=widgetState.pinned?ot('obs.widget.unpin'):ot('obs.widget.pin');
      }
      if(menu){
        const pinItem=menu.querySelector('[data-cmd="toggle_pin"]');
        const varItem=menu.querySelector('[data-cmd="toggle_variant"]');
        const editItem=menu.querySelector('[data-cmd="toggle_edit"]');
        const bgItem=menu.querySelector('[data-cmd="toggle_background"]');
        const borderItem=menu.querySelector('[data-cmd="toggle_border"]');
        const cardItem=menu.querySelector('[data-cmd="toggle_track_card"]');
        const clickItem=menu.querySelector('[data-cmd="click_through"]');
        const resetItem=menu.querySelector('[data-cmd="reset_position"]');
        const closeItem=menu.querySelector('[data-cmd="close"]');
        const bgLabels={
          transparent:ot('obs.widget.bg_transparent'),
          glass:ot('obs.widget.bg_glass'),
          custom:ot('obs.widget.bg_custom'),
        };
        if(pinItem)pinItem.textContent=widgetState.pinned?ot('obs.widget.unpin'):ot('obs.widget.pin');
        if(varItem)varItem.textContent=widgetState.variant==='track'?ot('obs.widget.orb_only'):ot('obs.widget.orb_track');
        if(editItem)editItem.textContent=layout.editable?ot('obs.widget.edit_exit'):ot('obs.widget.edit');
        if(bgItem)bgItem.textContent=ot('obs.widget.bg',{mode:bgLabels[widgetState.background]||bgLabels.transparent});
        if(borderItem)borderItem.textContent=ot('obs.widget.border',{state:widgetState.showBorder?ot('obs.on'):ot('obs.off')});
        if(cardItem)cardItem.textContent=ot('obs.widget.track_card',{state:widgetState.trackCardBg?ot('obs.on'):ot('obs.off')});
        if(clickItem)clickItem.textContent=ot('obs.widget.click_through');
        if(resetItem)resetItem.textContent=ot('obs.widget.reset_pos');
        if(closeItem)closeItem.textContent=ot('obs.widget.close');
      }
      if(editBtn)editBtn.setAttribute('aria-pressed',String(Boolean(layout.editable)));
    }

    toolbar.hidden=false;
    editBtn?.addEventListener('click',e=>{e.stopPropagation();layout.setEditable(!layout.editable);});
    if(!isWidget){
      if(pinBtn)pinBtn.hidden=true;
      if(variantBtn)variantBtn.hidden=true;
    }else{
      if(resizeHandles)resizeHandles.hidden=false;
      syncWidgetChrome();
      pinBtn?.addEventListener('click',e=>{e.stopPropagation();command('toggle_pin');});
      variantBtn?.addEventListener('click',e=>{e.stopPropagation();command('variant');});

      // Native edge/corner resizing for both Desktop Widget and Always-on-Top modes
      resizeHandles?.addEventListener('pointerdown',event=>{
        if(event.button!==0)return;
        const handle=event.target.closest('[data-resize-edge]');
        if(!handle)return;
        event.preventDefault();
        event.stopPropagation();
        if(menu)menu.hidden=true;
        command('resize_edge',{edge:handle.dataset.resizeEdge});
      });

      // Drag directly by the sphere or widget body (disabled while layout editor is active so items drag freely!)
      document.addEventListener('pointerdown',event=>{
        if(event.button!==0)return;
        if(layout.editable)return;
        if(event.target.closest('#window-toolbar, #widget-menu, #widget-resize-handles, #editor-bar'))return;
        if(menu)menu.hidden=true;
        command('move');
      });

      // Context menu on right click (clamped cleanly inside viewport + scrollable if window is short)
      document.addEventListener('contextmenu',event=>{
        event.preventDefault();
        if(!menu)return;
        syncWidgetChrome();
        menu.hidden=false;
        menu.scrollTop=0;
        const mw=menu.offsetWidth||180, mh=Math.min(menu.offsetHeight||240, Math.max(80, innerHeight-10));
        const left=Math.max(4,Math.min(event.clientX,innerWidth-mw-4));
        const top=Math.max(4,Math.min(event.clientY,innerHeight-mh-4));
        menu.style.left=left+'px';
        menu.style.top=top+'px';
      });
      document.addEventListener('click',event=>{
        if(menu && !menu.hidden && !event.target.closest('#widget-menu'))menu.hidden=true;
      });
      menu?.addEventListener('click',event=>{
        const btn=event.target.closest('button[data-cmd]');
        if(!btn)return;
        menu.hidden=true;
        const cmd=btn.dataset.cmd;
        if(cmd==='toggle_variant')command('variant');
        else if(cmd==='toggle_edit')layout.setEditable(!layout.editable);
        else if(cmd==='toggle_background')command('background');
        else command(cmd);
      });
    }
    addEventListener('keydown',event=>{
      if(event.key==='Escape'){
        if(menu && !menu.hidden){menu.hidden=true;return;}
        if(layout.editable){layout.setEditable(false);return;}
        command('close');
      }else if(!event.target?.closest?.('input, select, textarea') && (event.key==='e'||event.key==='E'||event.key==='у'||event.key==='У') && !event.ctrlKey && !event.altKey){
        layout.setEditable(!layout.editable);
      }
    });
    closeBtn.addEventListener('click',e=>{e.stopPropagation();command('close');});
  } else if(wallpaper){
    document.body.dataset.surface='wallpaper';
    let index=-1;
    orb.addEventListener('click',()=>{
      if(layout.editable)return;
      const list=settings?.visual.favorites?.length?settings.visual.favorites:visualizer.getPresetList().map(item=>item.id);
      if(list.length)visualizer.setManualStyle(list[++index%list.length]);
    });
    addEventListener('keydown',event=>{
      if(!event.target?.closest?.('input, select, textarea') && (event.key==='e'||event.key==='E') && !event.ctrlKey && !event.altKey)layout.setEditable(!layout.editable);
      else if(event.key==='Escape' && layout.editable)layout.setEditable(false);
    });
  } else {
    addEventListener('keydown',event=>{
      if(!event.target?.closest?.('input, select, textarea') && (event.key==='e'||event.key==='E') && !event.ctrlKey && !event.altKey)layout.setEditable(!layout.editable);
      else if(event.key==='Escape' && layout.editable)layout.setEditable(false);
    });
  }

  // Wire Widget Style tab inside #editor-bar for ALL widget surfaces (native desktop/floating AND preview!)
  const edBarWidget = document.getElementById('editor-bar');
  if (edBarWidget) {
    const wTabBtn = edBarWidget.querySelector('button[data-editor-tab="widget"]');
    if (wTabBtn) wTabBtn.hidden = !isWidget;
    if (isWidget) {
      const patchWStyle = patch => {
        if ((patch.background === 'glass' || patch.background === 'custom' || patch.trackCardBg === true) && !Object.hasOwn(patch, 'bgOpacity') && Number(widgetState.bgOpacity) < 0.12) {
          patch = { ...patch, bgOpacity: 0.72 };
        }
        widgetState = { ...widgetState, ...patch };
        composition.dataset.widgetVariant = widgetState.variant || 'orb';
        applyWidgetBackground(widgetState);
        const cmdBody = desktop
          ? (patch.variant ? { ticket: token, command: 'variant', variant: patch.variant }
            : Object.hasOwn(patch, 'showBorder') ? { ticket: token, command: 'toggle_border', showBorder: patch.showBorder }
            : { ticket: token, command: 'set_widget_style', ...patch })
          : { command: 'set_widget_style', ...patch };
        fetch('/api/visual/window', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(cmdBody),
        }).then(r => r.json().catch(() => ({}))).then(res => {
          if (res?.widget) {
            widgetState = { ...widgetState, ...res.widget };
            composition.dataset.widgetVariant = widgetState.variant || 'orb';
            applyWidgetBackground(widgetState);
          }
        }).catch(() => {});
      };
      edBarWidget.querySelector('select[data-widget-style="background"]')?.addEventListener('change', e => {
        patchWStyle({ background: e.target.value });
      });
      edBarWidget.querySelector('select[data-widget-style="variant"]')?.addEventListener('change', e => {
        patchWStyle({ variant: e.target.value });
      });
      edBarWidget.querySelector('input[data-widget-style="bgColor"]')?.addEventListener('input', e => {
        if (/^#[0-9a-fA-F]{6}$/.test(e.target.value)) patchWStyle({ background: 'custom', bgColor: e.target.value });
      });
      edBarWidget.querySelector('button[data-widget-toggle="trackCardBg"]')?.addEventListener('click', () => {
        patchWStyle({ trackCardBg: !widgetState.trackCardBg });
      });
      edBarWidget.querySelector('button[data-widget-toggle="showBorder"]')?.addEventListener('click', () => {
        patchWStyle({ showBorder: !widgetState.showBorder });
      });
      edBarWidget.querySelector('input[data-widget-num="bgOpacity"]')?.addEventListener('change', e => {
        const n = Number(e.target.value);
        if (Number.isFinite(n)) patchWStyle({ bgOpacity: Math.max(0, Math.min(1, n / 100)) });
      });
      edBarWidget.querySelector('input[data-widget-num="opacity"]')?.addEventListener('change', e => {
        const n = Number(e.target.value);
        if (Number.isFinite(n)) patchWStyle({ opacity: Math.max(0.15, Math.min(1, n / 100)) });
      });
    }
  }

  let lastServerData=null;
  function update(data, opts={}){
    if(!opts.fromDraft)lastServerData=data;
    const effectiveTheme=(preview && previewDraftTheme && !opts.fromDraft)
      ? {...data.theme,...previewDraftTheme}
      : data.theme;
    const effectiveData=effectiveTheme===data.theme ? data : {...data,theme:effectiveTheme};
    const {theme,visual,track}=effectiveData;
    if(effectiveData.enabled && !settings?.enabled)connectedAt=performance.now();
    settings=effectiveData;
    if(data.widget && isWidget){
      widgetState={...widgetState,...data.widget};
      composition.dataset.widgetVariant=widgetState.variant||'orb';
      applyWidgetBackground(widgetState);
      const pinBtn=document.getElementById('widget-pin');
      if(pinBtn)pinBtn.setAttribute('aria-pressed',String(Boolean(widgetState.pinned)));
    }
    const isSurfaceSync = desktop || wallpaper || ['desktop', 'floating', 'fullscreen', 'wallpaper'].includes(modeOverride);
    const useCustom = !isSurfaceSync && theme.appearanceMode === 'custom';
    const wProfile = isWidget && widgetState.profile && widgetState.profile !== 'inherit' ? widgetState.profile : '';
    const resolvedProfile = isWidget
      ? (wProfile || visual.profile)
      : ((isSurfaceSync || !theme.profile || theme.profile === 'inherit') ? visual.profile : theme.profile);
    const widgetFpsCap = isWidget && Number(widgetState.fps) >= 15 ? Number(widgetState.fps) : 0;
    const resolvedFps = isWidget
      ? (widgetFpsCap || theme.fps || visual.fps || 60)
      : (isSurfaceSync ? (visual.fps || 120) : (theme.fps || visual.fps || 60));
    const surfaceRenderScale = isWidget
      ? (Number(widgetState.renderScale) || Number(theme.renderScale) || Number(visual.renderScale) || 1)
      : (Number(theme.renderScale) || Number(visual.renderScale) || 1);
    const config = { ...visual, profile: resolvedProfile, renderScale: surfaceRenderScale };
    if (useCustom && theme.style !== 'inherit') config.style = theme.style;
    if (useCustom && theme.palette !== 'inherit') Object.assign(config, { palette: theme.palette, c1: theme.c1, c2: theme.c2, c3: theme.c3 });
    if (theme.mode === 'ncs') {
      if (config.ring === 'disabled') config.ring = 'bars';
      config.effects = { ...visual.effects, particles: theme.showNcsParticles };
    } else if (['minimal', 'compact', 'text'].includes(theme.mode)) config.ring = 'disabled';
    const effectiveFps = wallpaper ? Math.min(resolvedFps, 30) : resolvedFps;
    if (wallpaper) config.fps = effectiveFps;
    visualizer.configure(config, effectiveFps);
    const i18n=window.HearShapeI18n;
    const resolvedLang=i18n
      ? (isWidget
        ? i18n.normalizeLocale(effectiveData.appLang||i18n.getLang(),'ru')
        : i18n.resolveViewerLang(theme.viewerLang||effectiveData.viewerLang, effectiveData.appLang||i18n.getLang()))
      : 'ru';
    if(document.documentElement)document.documentElement.lang=resolvedLang;
    if(standaloneHint){
      window.HearShapeI18n?.applyDom(standaloneHint,resolvedLang);
      standaloneHint.hidden=false;
    }
    const missingBanner=document.getElementById('theme-missing-banner');
    if(missingBanner){
      const isMissing=!preview && !isWidget && data.themeStatus==='missing';
      missingBanner.hidden=!isMissing;
      if(isMissing){
        const name=data.requestedTheme||themeParam;
        missingBanner.textContent=i18n
          ? i18n.t('obs.theme_missing',{name},resolvedLang)
          : `Тема OBS «${name}» не найдена. Выберите существующую тему в HearShape или обновите ссылку Browser Source.`;
      }
    }
    if(preview && parent!==window){
      parent.postMessage({
        type:'hearshape-live-status',
        live:Boolean(data.live),
        liveReason:data.liveReason||'',
        enabled:Boolean(data.enabled),
        themeStatus:data.themeStatus||'default',
        configVersion:Number(data.configVersion||1),
      },location.origin);
    }
    if(!data.live && !demoActive){lastAudio=0;visualizer.disconnectAudio();}
    layout.apply(theme,visualizer.reduced);
    applyDemoDisplay();
    if(demoActive && !demoTimer)setDemoMode(true);
  }

  function visibility(){
    const now=performance.now(),theme=settings?.theme;
    const silent=now-Math.max(lastAudio,connectedAt)>=(theme?.hideDelay||0)*1000+300;
    const persistent=preview || desktop || wallpaper || ['brb','starting','background'].includes(theme?.mode);
    // Demo test scene is always visible regardless of OBS live audio routing / musicOnly filter!
    const hidden=demoActive
      ? false
      : (!settings?.enabled || !settings.live || (!persistent && theme.autoHide && silent));
    composition.dataset.hidden=String(hidden);
    composition.dataset.quiet=String(demoActive ? false : silent);
    titles.tick();
    if(!hidden && !orb.hidden){
      clearTimeout(stopTimer);stopTimer=null;visualizer.start();
    }else if(visualizer.running && !stopTimer){
      stopTimer=setTimeout(()=>{
        stopTimer=null;
        if(composition.dataset.hidden==='true'||orb.hidden)visualizer.stop();
      },700);
    }
  }

  function connect(){
    const addr=new URL('/ws/viz',location.href);
    addr.protocol=location.protocol==='https:'?'wss:':'ws:';
    addr.searchParams.set('overlay','1');
    if(modeOverride)addr.searchParams.set('mode',modeOverride);
    if(themeParam)addr.searchParams.set('theme',themeParam);
    if(preview)addr.searchParams.set('preview','1');
    if(desktop||wallpaper)addr.searchParams.set('surface','desktop');
    socket=new WebSocket(addr);
    socket.onopen=()=>{retry=350;wsFailures=0;};
    socket.onmessage=event=>{
      try{
        const message=JSON.parse(event.data);
        if(message.overlay)update(message.overlay);
        if(message.visual_state && !demoActive){
          const customStyle=settings?.theme?.appearanceMode==='custom' && settings?.theme?.style!=='inherit';
          const customPalette=settings?.theme?.appearanceMode==='custom' && settings?.theme?.palette!=='inherit';
          visualizer.syncVisualState(message.visual_state,{ignoreStyle:customStyle,ignoreColor:customPalette});
        }
        if(Object.hasOwn(message,'clock'))titles.setClock(message.clock);
        if(message.audio && !demoActive){
          if(!message.audio.silent)lastAudio=performance.now();
          visualizer.ingestVizFrame(message.audio);
        }
      }catch(error){console.warn('HearShape overlay update',error);}
    };
    socket.onclose=()=>{
      visualizer.disconnectAudio();titles.setClock(null);
      if(desktop){
        wsFailures++;
        // If the HearShape server went down, close orphaned desktop/floating/fullscreen windows cleanly
        if(wsFailures>=3){window.close();return;}
      }
      reconnect=setTimeout(connect,retry);retry=Math.min(4000,retry*1.65);
    };
  }

  const timer=setInterval(visibility,100);
  addEventListener('pagehide',event=>{
    if(event.persisted)return;
    clearInterval(timer);clearTimeout(reconnect);clearTimeout(stopTimer);
    if(demoTimer){clearInterval(demoTimer);demoTimer=null;}
    if(socket){socket.onclose=null;socket.close();}
    visualizer.dispose();titles.dispose();
  });
  connect();
})();

(() => {
  'use strict';

  const { styles, clamp, ease }=window.HearShapeVisualPresets;
  // Each row names three different musical shape controls and an alternative color family.
  const designs={
    liquid:       [['bassline','lift','vocal'],       ['#3e36c5','#f233a6','#ffb65d']],
    iridescence:  [['width','harmony','brightness'],  ['#355bdf','#9e63f6','#f3f897']],
    plasma:       [['kick','distortion','snare'],     ['#2855e8','#ff4598','#feac68']],
    nebula:       [['air','reprise','width'],         ['#4e33d9','#ce4e90','#ffc879']],
    aurora:       [['air','vocal','lift'],            ['#1644a7','#47e3b8','#ef935b']],
    hyperwave:    [['snare','mid','beat'],            ['#693ce1','#f96ea4','#f8d273']],
    stardust:     [['sub','width','harmony'],          ['#296cf6','#d88fda','#ffd1a0']],
    prism:        [['bassline','melody','peak'],      ['#275bd9','#c856fc','#ffc96b']],
    metal:        [['sub','synth','distortion'],      ['#1b456a','#5a9b9e','#ffd291']],
    fractal:      [['texture','melody','reprise'],    ['#205fb2','#27ceaa','#ffb2f9']],
    singularity:  [['sub','width','peak'],            ['#553cc9','#ff5491','#ffd27f']],
    sakura:       [['vocal','melody','peak'],          ['#ab44a2','#ff7d9d','#f5cb72']],
    ocean:        [['bassline','water','air'],        ['#123d92','#338add','#a2efdd']],
    pulse:        [['kick','high','rhythm'],          ['#372aca','#55a2ef','#a7f85b']],
    particles:    [['sub','snare','harmony'],         ['#ed5981','#715bdb','#65ffe4']],
    obsidian:     [['sub','distortion','peak'],       ['#492fbe','#c23e6b','#ff663b']],
    mosaic:       [['kick','rhythm','melody'],        ['#1e6add','#f45f8a','#e9f67f']],
    vortex:       [['bassline','synth','lift'],       ['#4b4bf1','#ff4b9c','#ffba62']],
    bio:          [['water','texture','harmony'],     ['#12497b','#51ccec','#d6f768']],
  };

  class VisualMorphology {
    constructor(){
      this.values=Object.fromEntries(styles.map(({id})=>[id,[0,0,0,0]]));
    }

    advance(dt,a,m,layers,options,reduced){
      const shape=options.shapeVariation;
      const motion=options.calm ? .28 : reduced ? .41 : 1;
      const traits={
        ...a, ...m, kick:Math.max(a.kick*.74,a.beat*.44),
        snare:Math.max(a.snareBand,a.snare*a.onset), lift:Math.max(a.build,m.lift),
      };
      for(const {id} of layers){
        const record=this.values[id];
        const [features]=designs[id];
        for(let i=0;i<3;i++){
          const pulse=i===0 && (features[i]==='kick'||features[i]==='snare');
          const target=clamp((traits[features[i]]||0)*shape*motion,0,1.32);
          const seconds=target>record[i]?(pulse?.09:.31):(pulse?.38:.81);
          record[i]=ease(record[i],target,dt,seconds);
        }
        const variation=clamp((.41*m.energy+.29*m.lift+.18*m.reprise+.20*a.melody)*options.colorVariation);
        record[3]=ease(record[3],variation*(reduced?.69:1),dt,1.08);
      }
    }
  }

  window.HearShapeVisualMorphology=VisualMorphology;
  window.HearShapeMorphDesigns=designs;
})();

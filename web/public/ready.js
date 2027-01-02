// Runs in the head, after the stylesheets. Holds the page until its HTML has all arrived and its
// fonts and logo can be drawn, so everything appears once, in place, at the right section when the
// link names one. The fonts come with fonts.css, but a browser needs a moment to unpack them.
// Never holds longer than 3 seconds.
(()=>{
 'use strict';
 const root=document.documentElement,show=()=>root.removeAttribute('data-loading');
 // The built page says dates. Once the HTML is in, and before it is drawn, they become "5 min ago".
 const ago=at=>{
  const minutes=Math.round((Date.now()-at)/60000),hours=Math.round(minutes/60),days=Math.round(hours/24);
  return minutes<1?'just now':minutes<60?minutes+' min ago':hours<24?hours+' h ago':days<30?days+(days===1?' day ago':' days ago'):'';
 };
 document.addEventListener('readystatechange',()=>{
  for(const time of document.querySelectorAll('time[data-ago]'))time.textContent=ago(Date.parse(time.dateTime))||time.textContent;
 },{once:true});
 addEventListener('load',()=>setTimeout(()=>root.setAttribute('data-loaded',''),100),{once:true});
 if(!document.fonts?.load)return;
 root.setAttribute('data-loading','');
 setTimeout(show,3000);
 const parts=['400 1em GarrettGeistPage','700 1em GarrettGeistPage','900 1em GarrettGeistPage','400 1em GarrettMonoPage'].map(font=>document.fonts.load(font));
 const logo=new Image();logo.src='/agent.png';parts.push(logo.decode());
 // Two frames after the last of the HTML, so a link to a section has already jumped there.
 parts.push(new Promise(done=>document.addEventListener('readystatechange',()=>location.hash?requestAnimationFrame(()=>requestAnimationFrame(done)):done(),{once:true})));
 Promise.allSettled(parts).then(show);
})();

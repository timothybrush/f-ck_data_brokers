'use strict';
document.addEventListener('click',event=>{
 const menu=document.querySelector('.site-menu[open]');
 if(menu&&(!menu.contains(event.target)||event.target.closest('nav a')))menu.open=false;
});
document.addEventListener('keydown',event=>{
 const menu=event.key==='Escape'&&document.querySelector('.site-menu[open]');
 if(menu){menu.open=false;menu.querySelector('summary').focus();}
});

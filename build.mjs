import { mkdir, copyFile } from 'node:fs/promises';
await mkdir(new URL('./dist/',import.meta.url),{recursive:true});
for(const file of ['index.html','app.js','style.css'])await copyFile(new URL('./web/'+file,import.meta.url),new URL('./dist/'+file,import.meta.url));
console.log('FRAME STUDIO: interfaz web preparada en dist.');

import { copyFile, mkdir } from 'node:fs/promises';

await mkdir('dist/legacy', { recursive: true });
await copyFile('legacy/index.html', 'dist/legacy/index.html');
await copyFile('legacy/app.js', 'dist/legacy/app.js');
await copyFile('legacy/styles.css', 'dist/legacy/styles.css');
await copyFile('legacy/app.js', 'dist/app.js');
await copyFile('legacy/styles.css', 'dist/styles.css');

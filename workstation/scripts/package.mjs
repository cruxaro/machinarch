import { cp, mkdir, readdir, rename, rm, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';

const target = resolve('../src/machinarch/workstation_dist');
const staging = target + '.stage';
const names = (await readdir('dist')).filter(name => name !== 'index.html').sort();
const asset = /^[A-Za-z0-9_-]+-[A-Za-z0-9_-]{8,}\.(js|css|woff2|svg)$/;
if (!names.length || names.length > 64 || names.some(name => !asset.test(name))) {
  throw new Error('Unexpected workstation output');
}
await rm(staging, { recursive: true, force: true });
await mkdir(staging);
await mkdir(staging + '/assets');
for (const name of names) await cp('dist/' + name, staging + '/assets/' + name);
await cp('dist/index.html', staging + '/index.html');
await writeFile(staging + '/manifest.json', JSON.stringify(names) + '\n');
await mkdir(staging + '/licenses');
for (const font of ['barlow-condensed', 'ibm-plex-mono', 'ibm-plex-sans']) {
  await cp('node_modules/@fontsource/' + font + '/LICENSE', staging + '/licenses/' + font + '.txt');
}
await rm(target, { recursive: true, force: true });
await rename(staging, target);

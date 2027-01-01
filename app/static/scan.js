// Sends the camera's view to the app, one picture at a time, until it finds a barcode. Without a camera, the photo form is still there.
const form = document.getElementById('scan'), live = document.getElementById('live'), video = document.getElementById('camera'), say = document.getElementById('say');
const hint = say.textContent, canvas = document.createElement('canvas');
const cameras = document.getElementById('cameras'), size = { width: { ideal: 1920 }, height: { ideal: 1080 } };
let stream, last = '', run = 0;
let chosen = {};   // the camera picked on this device, if it has several
try { chosen = JSON.parse(localStorage.getItem('camera')) || {}; } catch { }

const wait = ms => new Promise(done => setTimeout(done, ms));

function picture() {   // the part inside the box, with some room around it
  const width = video.videoWidth, height = Math.round(video.videoHeight * .6), scale = Math.min(1, 1280 / width);
  canvas.width = width * scale;
  canvas.height = height * scale;
  canvas.getContext('2d').drawImage(video, 0, video.videoHeight * .2, width, height, 0, 0, canvas.width, canvas.height);
  return new Promise(done => canvas.toBlob(done, 'image/jpeg', .75));
}

function stop() {
  run++;
  stream?.getTracks().forEach(track => track.stop());
  stream = null;
}

const open = which => navigator.mediaDevices.getUserMedia({ audio: false, video: { ...which, ...size } });

async function list(current) {   // browsers only give cameras' names once one has been allowed
  const all = (await navigator.mediaDevices.enumerateDevices().catch(() => [])).filter(d => d.kind === 'videoinput' && d.deviceId);
  cameras.replaceChildren(...all.map((d, i) => new Option(d.label || `Camera ${i + 1}`, d.deviceId, false, d.deviceId === current)));
  if (!current) cameras.selectedIndex = -1;
  cameras.parentElement.hidden = all.length < 2;
  return all;
}

async function start() {
  const mine = ++run;
  let found, all;
  try {
    found = chosen.id && await open({ deviceId: { exact: chosen.id } }).catch(() => null);
    found ||= await open({ facingMode: 'environment' });   // the back one, on a phone
    all = await list(found.getVideoTracks()[0].getSettings().deviceId);
    const renamed = all.find(d => d.label && d.label === chosen.label);   // browsers sometimes give a camera a new ID
    if (renamed && renamed.deviceId !== cameras.value) {
      found.getTracks().forEach(track => track.stop());
      found = await open({ deviceId: { exact: renamed.deviceId } });
      cameras.value = renamed.deviceId;
    }
  } catch {   // no camera, it wasn't allowed, or something else is using it
    found?.getTracks().forEach(track => track.stop());
    if (mine === run && (await list()).length > 1 && mine === run) {
      live.hidden = false;
      say.textContent = 'That camera didn\'t start. Choose another one, or take a photo below.';
    }
    return;
  }
  if (mine !== run) { found.getTracks().forEach(track => track.stop()); return; }
  stream = found;
  video.srcObject = stream;
  live.hidden = false;
  say.textContent = hint;
  await video.play().catch(() => {});
  for (let tries = 0; mine === run; tries++) {
    await wait(250);
    if (!video.videoWidth) continue;
    const data = new FormData();
    data.set('live', '1');
    if (form.elements.wanted) data.set('wanted', '1');
    data.set('photo', await picture(), 'camera.jpg');
    try {
      const reply = await fetch(form.action, { method: 'POST', body: data });
      if (reply.redirected) { stop(); location.reload(); return; }   // signed out
      if (!reply.ok) throw 0;
      const answer = await reply.json();
      if (mine !== run) return;
      if (answer.go && answer.go === last) { say.textContent = 'Got it. Looking it up…'; stop(); navigator.vibrate?.(60); location = answer.go; return; }
      last = answer.go;   // the same answer twice in a row, in case one was misread
      say.textContent = answer.problem || (tries > 60 ? 'Still looking. Try better light, or take a photo below.' : hint);
    } catch {
      say.textContent = 'Couldn\'t reach the app. Still trying…';
      await wait(2000);
    }
  }
}

document.addEventListener('visibilitychange', () => document.hidden ? stop() : start());
addEventListener('pagehide', stop);
addEventListener('pageshow', event => { if (event.persisted) start(); });
cameras.addEventListener('change', () => {
  chosen = { id: cameras.value, label: cameras.selectedOptions[0].text };
  try { localStorage.setItem('camera', JSON.stringify(chosen)); } catch { }
  stop();
  start();
});
navigator.mediaDevices?.addEventListener('devicechange', () => stream ? list(stream.getVideoTracks()[0].getSettings().deviceId) : document.hidden || start());   // one was plugged in
form.addEventListener('change', () => form.requestSubmit());
if (navigator.mediaDevices) start();

// Sends the camera's view to the app, one picture at a time, until it finds a barcode. Without a camera, the photo form is still there.
const form = document.getElementById('scan'), live = document.getElementById('live'), video = document.getElementById('camera'), say = document.getElementById('say');
const hint = say.textContent, canvas = document.createElement('canvas');
let stream, last = '', run = 0;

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

async function start() {
  const mine = ++run;
  let found;
  try {
    found = await navigator.mediaDevices.getUserMedia({ audio: false, video: { facingMode: 'environment', width: { ideal: 1920 }, height: { ideal: 1080 } } });
  } catch { return; }   // no camera, or it wasn't allowed
  if (mine !== run) { found.getTracks().forEach(track => track.stop()); return; }
  stream = found;
  video.srcObject = stream;
  live.hidden = false;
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
form.addEventListener('change', () => form.requestSubmit());
if (navigator.mediaDevices) start();

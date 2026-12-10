// MediaPipe landmark pairs: [a, b, side] where side is 'left', 'right' or null
const BONES = [
  [11, 12, null], [23, 24, null],
  [11, 13, 'left'], [13, 15, 'left'], [11, 23, 'left'], [23, 25, 'left'], [25, 27, 'left'], [27, 29, 'left'], [29, 31, 'left'], [27, 31, 'left'], [7, 11, 'left'],
  [12, 14, 'right'], [14, 16, 'right'], [12, 24, 'right'], [24, 26, 'right'], [26, 28, 'right'], [28, 30, 'right'], [30, 32, 'right'], [28, 32, 'right'], [8, 12, 'right'],
];
const JOINTS = [7, 8, 11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32];

/**
 * Draws one analysed frame into the box (x, y, w, h), which must have the frame's aspect ratio.
 * `frame` needs landmarks, visibility, side, highlight and active (as sent by the server).
 */
function drawSkeleton(ctx, frame, x, y, w, h) {
  const pt = i => [x + frame.landmarks[i][0] * w, y + frame.landmarks[i][1] * h];
  const vis = i => frame.visibility[i] >= 0.5;
  const highlight = new Set(frame.highlight);
  const bad = frame.active.length > 0;

  ctx.lineCap = 'round';
  for (const [a, b, side] of BONES) {
    if (!vis(a) || !vis(b)) continue;
    const near = side === null || side === frame.side;
    ctx.strokeStyle = highlight.has(a) && highlight.has(b) ? '#ff5d5d' : near ? '#3ddc84' : 'rgba(255,255,255,0.35)';
    ctx.lineWidth = near ? 5 : 3;
    const [x1, y1] = pt(a), [x2, y2] = pt(b);
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2, y2);
    ctx.stroke();
  }
  for (const i of JOINTS) {
    if (!vis(i)) continue;
    const [px, py] = pt(i);
    const hot = highlight.has(i);
    ctx.fillStyle = hot ? '#ff5d5d' : bad ? '#ffc84a' : '#ffffff';
    ctx.beginPath();
    ctx.arc(px, py, hot ? 9 : 5, 0, Math.PI * 2);
    ctx.fill();
  }
}

/** Sizes a canvas's backing store to its CSS box and returns a context in CSS pixels. */
function fitCanvas(canvas) {
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth, h = canvas.clientHeight;
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
  }
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  return { ctx, w, h };
}

// Original 1672 × 941 puppet set. The offline animator and the browser use
// these same camera gates, pivots and pose curves to register every expression.
export const gates = {
  wide: [0, 0, 1672, 940.5],
  emma: [54, 22, 832, 468],
  alex: [770, 22, 832, 468],
};
export const cycle = 12;
export const fps = 24;
const stride = 1 / 12;
const neutral = [0, 0, 0, 0, 0, 0];

// Six controls: body lean, shoulder lift, head tilt, forward nod, wrist turn, hand lift.
// Held poses with small anticipations give the gestures different timing on the two hosts.
const marks = {
  Emma: [
    [0, neutral],
    [0.7, [-1.0, -0.8, 1.6, -1.5, -3, -3]],
    [1.6, [1.3, 2.2, -3.5, 3.5, 6, 13]],
    [2.5, [1.6, 1.6, -2.9, 0.7, 8, 18]],
    [3.2, [0.8, 0, -0.8, 2, 2, 6]],
    [4.4, [-0.4, -1, 1.9, -2, -5, -7]],
    [5.2, [-1.1, 1, 3.2, -2.5, -7, -5]],
    [6.1, [0.5, 0.6, -1.7, 4.0, 3, 8]],
    [6.7, [0.2, -0.5, 0.7, -1.0, 2, 5]],
    [7.2, [0.6, 0.8, -1.2, 2.0, 1, 3]],
    [8.7, [-1.4, -1.8, 2.8, -2.2, -5, -7]],
    [10.0, [0.4, 1.5, -1.4, 1.0, 5, 11]],
    [11.1, [0.6, 0.4, -1, 1.3, 2, 5]],
    [12, neutral],
  ],
  Alex: [
    [0, neutral],
    [0.8, [0.4, 0.6, -1.6, 1.4, 2, 1.3]],
    [1.5, [-0.7, -0.6, 1.5, 4.5, -2, -1]],
    [2.1, [0.3, 0.8, -0.5, -1, 1, 1]],
    [2.6, [-0.3, 0, 1.1, 2.3, 0, 0]],
    [3.7, [0.8, -1.3, -2.2, -1.6, 2, -1]],
    [4.8, [-1.5, 2.3, 3.8, 2.7, -4, 4]],
    [5.6, [-1, 1.6, 2.9, 1.6, -3, 5]],
    [6.7, [0.8, -0.8, -1.4, -1.2, 2, -1]],
    [8.3, [-1.1, 1.7, 2.2, 3.2, -3, 4]],
    [8.9, [0.2, 0.4, -1.1, -1, 0, 1]],
    [9.5, [-0.4, 0.8, 1.1, 2, -1, 3]],
    [10.6, [1.2, -1.6, -3, -2.4, 1, -1]],
    [12, neutral],
  ],
};
function controls(actor, time) {
  const phase =
    Math.floor(((Math.max(0, time) % cycle) + 0.000001) / stride) * stride;
  const beats = marks[actor];
  const end = beats.findIndex((b) => b[0] > phase);
  if (end < 1) return neutral;
  const [ta, a] = beats[end - 1],
    [tb, b] = beats[end];
  const p = (phase - ta) / (tb - ta),
    blend = p * p * (3 - 2 * p);
  return a.map((v, i) => v + (b[i] - v) * blend);
}
function matrix(pivotX, pivotY, deg, x, y, sx = 1, sy = 1) {
  const a = (deg * Math.PI) / 180,
    cs = Math.cos(a),
    sn = Math.sin(a);
  const m = [cs * sx, sn * sx, -sn * sy, cs * sy, 0, 0];
  m[4] = pivotX + x - m[0] * pivotX - m[2] * pivotY;
  m[5] = pivotY + y - m[1] * pivotX - m[3] * pivotY;
  return m;
}
function compose(p, q) {
  return [
    p[0] * q[0] + p[2] * q[1],
    p[1] * q[0] + p[3] * q[1],
    p[0] * q[2] + p[2] * q[3],
    p[1] * q[2] + p[3] * q[3],
    p[0] * q[4] + p[2] * q[5] + p[4],
    p[1] * q[4] + p[3] * q[5] + p[5],
  ];
}
export function actorPose(actor, time) {
  const emma = actor === "Emma",
    [lean, lift, tilt, nod, roll, raise] = controls(actor, time);
  const body = matrix(
    emma ? 465 : 1195,
    730,
    lean * 1.25,
    lean * 0.82,
    -lift * 1.4,
    1,
    1 + lift * 0.003,
  );
  const head = compose(
    body,
    matrix(
      emma ? 494 : 1206,
      405,
      tilt * 1.42,
      nod * (emma ? 1 : -1) * 2.2,
      nod * 1.35,
      1 + nod * 0.005,
      1 - nod * 0.006,
    ),
  );
  const hand = emma
    ? matrix(203, 590, roll * 0.82, roll * 0.7, -raise * 1.40)
    : matrix(1090, 699, roll * 0.65, roll * 0.7, -raise * 1.25);
  return { body, head, hand };
}
export function faceMatrix(actor, shot, width, height, time) {
  const [x, y, w, h] = gates[shot];
  const scale = Math.max(width / w, height / h);
  return compose(
    [
      scale,
      0,
      0,
      scale,
      (width - w * scale) / 2 - x * scale,
      (height - h * scale) / 2 - y * scale,
    ],
    actorPose(actor, time).head,
  );
}

"use strict";

function drawStart() {
  const c = $("canvas"),
    r = c.getBoundingClientRect(),
    d = Math.min(window.devicePixelRatio || 1, 2);
  if (c.width !== Math.floor(r.width * d) || c.height !== Math.floor(r.height * d)) {
    c.width = r.width * d;
    c.height = r.height * d;
  }
  const ctx = c.getContext("2d");
  ctx.setTransform(d, 0, 0, d, 0, 0);
  ctx.clearRect(0, 0, r.width, r.height);
  return [ctx, r.width, r.height];
}

function drawAtlasCover(name) {
  const [ctx, width, height] = drawStart();
  // Keep the contours consistent when the same project is opened again.
  let seed = 0;
  for (const letter of name) seed = (seed * 31 + letter.codePointAt(0)) % 997;
  const phase = (seed / 997 - 0.5) * 0.6;
  ctx.translate(width * 0.47, height * 0.51);
  ctx.scale(width / 535, height / 460);
  ctx.lineWidth = 0.85;
  for (let layer = 0; layer < 90; layer++) {
    const ratio = layer / 90;
    const angle = -0.42 + 0.5 * ratio;
    ctx.beginPath();
    for (let point = 0; point <= 350; point++) {
      const t = (point / 350) * 2 * Math.PI;
      const x =
        (218 - 101 * ratio) * Math.cos(t) +
        65 * Math.cos(2 * t + 3.1 * ratio + phase) +
        18 * Math.cos(3 * t + ratio) -
        5;
      const y =
        (115 - 10 * ratio) * Math.sin(t) +
        55 * Math.sin(2 * t + 4.9 * ratio) +
        15 * Math.sin(3 * t + ratio + phase);
      ctx.lineTo(
        x * Math.cos(angle) - y * Math.sin(angle) - 40 + 78 * ratio,
        x * Math.sin(angle) + y * Math.cos(angle) + 54 * ratio,
      );
    }
    ctx.strokeStyle = `rgba(236,245,255,${0.78 - 0.28 * ratio})`;
    ctx.stroke();
  }
}

function drawRoom(focusId, groups, display) {
  const [g, w, h] = drawStart(),
    small = w < 560;
  const s = Math.min(w / (small ? 830 : 915), (h - (small ? 116 : 145)) / 610);
  const ox = w * 0.456,
    oy = h * 0.54 - 110 * s;
  g.translate(ox, oy);
  g.scale(s, s);
  const point = ([x, y, z]) => [(x - y) * 0.866, (x + y) * 0.46 - z];
  const path = (pts, fill, stroke, width = 1, closed = true) => {
    g.beginPath();
    pts.forEach(([a, b], i) => (i ? g.lineTo(a, b) : g.moveTo(a, b)));
    if (closed) g.closePath();
    if (fill) {
      g.fillStyle = fill;
      g.fill();
    }
    if (stroke) {
      g.strokeStyle = stroke;
      g.lineWidth = width;
      g.stroke();
    }
  };
  const face = (pts, f, stroke, width) => path(pts.map(point), f, stroke, width);
  const line = (pts, c, width = 1) => path(pts.map(point), null, c, width, false);
  const box = (x, y, z, l, b, t, pal) => {
    const X = x + l,
      Y = y + b,
      Z = z + t;
    face(
      [
        [x, Y, z],
        [X, Y, z],
        [X, Y, Z],
        [x, Y, Z],
      ],
      pal[1],
      pal[1],
      0.5,
    );
    face(
      [
        [X, y, z],
        [X, Y, z],
        [X, Y, Z],
        [X, y, Z],
      ],
      pal[2],
      pal[2],
      0.5,
    );
    face(
      [
        [x, y, Z],
        [X, y, Z],
        [X, Y, Z],
        [x, Y, Z],
      ],
      pal[0],
      pal[0],
      0.5,
    );
  };
  const shade = (x, y, l, b, col, blur, z = 0) => {
    g.save();
    g.filter = "blur(" + Math.max(1, blur * s) + "px)";
    face(
      [
        [x, y, z],
        [x + l, y, z],
        [x + l, y + b, z],
        [x, y + b, z],
      ],
      col,
    );
    g.restore();
  };
  const charcoal = ["#4a4b46", "#2a2b27", "#111310"],
    concrete = ["#fcfcf7", "#e7e5df", "#c9c8c0"],
    metal = ["#aaa9a1", "#666863", "#414342"],
    oak = ["#ebd4ad", "#b69772", "#d0b38c"];
  shade(-13, 10, 544, 399, "#66574542", 24, -23);
  box(-10, -10, -20, 520, 404, 20, concrete);
  box(-9, -9, 0, 10, 398, 198, concrete);
  box(0, -10, 0, 510, 11, 198, ["#fffef9", "#d6d5ce", "#bdbbb2"]);
  for (let i = 1; i < 6; i++)
    line(
      [
        [0, 65 * i, 0.2],
        [509, 65 * i, 0.2],
      ],
      "#d9d7d0",
      0.7,
    );
  for (let i = 1; i < 8; i++)
    line(
      [
        [65 * i, 1, 0.2],
        [65 * i, 394, 0.2],
      ],
      "#d9d7d0",
      0.7,
    );
  for (let i = 0; i < 27; i++) box(1, 7 + i * 13.9, 5, 4.7, 8, 186, ["#d8c6a9", "#c6b393", "#e1d2b9"]);
  box(4, 4, 0, 3, 378, 7, metal);
  for (let i = 1; i < 7; i++)
    line(
      [
        [73 * i, 1, 1],
        [73 * i, 1, 198],
      ],
      "#b9b8b2",
      0.75,
    );
  box(8, 1, 0, 492, 2, 6, metal);
  shade(80, 4, 350, 55, "#3d362950", 13);
  box(96, 6, 8, 315, 41, 38, concrete);
  for (let i = 1; i <= 3; i++)
    line(
      [
        [96 + i * 79, 47, 9],
        [96 + i * 79, 47, 45],
      ],
      "#b3b0a7",
    );
  if (groups[1].length) {
    box(332, 13, 46, 65, 29, 12, charcoal);
    for (let i = 0; i < 10; i++)
      line(
        [
          [339 + i * 2.7, 42, 50],
          [339 + i * 2.7, 42, 54],
        ],
        "#75776a",
        0.95,
      );
    box(382, 42.5, 50, 5, 1, 2, ["#aaa", "#d6dbcd", "#bbb"]);
  }
  if (groups[2].length && !display) {
    box(175, 4, 50, 146, 16, 80, metal);
    for (let n = 0; n < 6; n++) box(185 + n * 21, 21, 79, 13, 2, 16, charcoal);
  } else if (groups[2].length) {
    box(142, 3, 66, 210, 8, 116, charcoal);
    const dark = g.createLinearGradient(80, -45, 322, 90);
    dark.addColorStop(0, "#383d40");
    dark.addColorStop(0.6, "#202426");
    dark.addColorStop(1, "#121518");
    face(
      [
        [146, 11, 70],
        [348, 11, 70],
        [348, 11, 178],
        [146, 11, 178],
      ],
      dark,
    );
    face(
      [
        [146, 11, 70],
        [173, 11, 70],
        [241, 11, 178],
        [146, 11, 178],
      ],
      "#ffffff08",
    );
    for (let j = 0; j < 3; j++)
      face(
        [
          [233 + 8 * j, 11, 113],
          [238 + 8 * j, 11, 113],
          [247 + 8 * j, 11, 133],
          [242 + 8 * j, 11, 133],
        ],
        "#ebece1",
      );
    box(242, 11, 181, 13, 7, 5, charcoal);
  }
  shade(96, 103, 309, 246, "#afaa9b55", 8);
  box(92, 88, 0, 326, 282, 1, ["#d6d4ca", "#bfbcb1", "#bfbcb1"]);
  function chair(x, y, dir) {
    shade(x - 25, y - 24, 56, 52, "#302c213a", 7, 1);
    for (const i of [-1, 1])
      for (const j of [-1, 1])
        line(
          [
            [x + 19 * i, y + 18 * j, 1],
            [x + 15 * i, y + 16 * j, 39],
          ],
          "#42433f",
          3,
        );
    const seat = ["#565956", "#3c3e3a", "#2e302e"];
    box(x - 24, y - 23, 36, 48, 46, 7, seat);
    const a = x + dir * 22,
      b = x + dir * 29;
    face(
      [
        [a, y - 23, 41],
        [a, y + 23, 41],
        [b, y + 23, 75],
        [b, y + 20, 80],
        [b, y - 20, 80],
        [b, y - 23, 75],
      ],
      dir === 1 ? "#383b37" : "#555853",
      "#41433f",
      1,
    );
    line(
      [
        [a + dir * 2, y + 23, 38],
        [b + dir * 2, y + 23, 75],
        [b + dir * 2, y + 19, 80],
        [b + dir * 2, y - 20, 80],
      ],
      "#292c29",
      3,
    );
    for (let d of [-1, 1])
      line(
        [
          [x - 12 * dir, y + 23 * d, 41],
          [x - 12 * dir, y + 23 * d, 56],
          [x + 24 * dir, y + 23 * d, 56],
        ],
        "#2a2b28",
        2.2,
      );
  }
  for (let y of [145, 226, 307]) chair(148, y, -1);
  shade(188, 109, 142, 250, "#332e2233", 11, 2);
  for (let y of [135, 304]) box(208, y, 2, 98, 12, 68, charcoal);
  box(183, 94, 69, 148, 259, 7, oak);
  for (let i = 1; i < 37; i++)
    line(
      [
        [183 + i * 4, 94, 76],
        [183 + i * 4, 353, 76],
      ],
      i % 4 ? "#b4835226" : "#b4835245",
      0.65,
    );
  box(252, 216, 76, 11, 55, 1, metal);
  if (groups[0].length) {
    box(235, 161, 76, 43, 20, 3, charcoal);
    face(
      [
        [234, 180, 80],
        [279, 180, 80],
        [279, 169, 106],
        [234, 169, 106],
      ],
      "#202422",
      "#444643",
      1.8,
    );
    face(
      [
        [237, 179, 82],
        [276, 179, 82],
        [276, 170, 103],
        [237, 170, 103],
      ],
      "#404849",
    );
    for (let j = 0; j < 3; j++)
      line(
        [
          [241, 177 - j * 2.5, 86 + j * 5],
          [259 + j * 6, 177 - j * 2.5, 86 + j * 5],
        ],
        "#d6d9cd",
        1.7,
      );
  }
  for (let y of [145, 226, 307]) chair(366, y, 1);
  const route = [
    [257, 171, 94],
    [257, 101, 94],
    [366, 101, 94],
    [366, 29, 55],
    [366, 29, 123],
    [308, 11, 123],
  ];
  if (groups.every((group) => group.length)) {
    g.setLineDash([5, 4]);
    line(route, "#e25325", 2);
    g.setLineDash([]);
  }
  const locations = [[257, 171, 94], [366, 29, 55], display ? [308, 11, 123] : [289, 22, 101]];
  const ends = small
    ? [
        [0.19, 0.67],
        [0.843, 0.69],
        [0.81, 0.285],
      ]
    : [
        [0.168, 0.663],
        [0.86, 0.68],
        [0.85, 0.252],
      ];
  locations.forEach((p, i) => {
    const el = $('.pin[data-group="' + i + '"]');
    if (!el) return;
    const start = point(p),
      anchorX = Math.min(w - el.offsetWidth / 2 - 9, Math.max(el.offsetWidth / 2 + 9, w * ends[i][0])),
      anchorY = h * ends[i][1];
    el.style.left = anchorX + "px";
    el.style.top = anchorY + "px";
    const end = [(anchorX - ox) / s, (anchorY - oy) / s];
    const elbow = [end[0], start[1] + (i === 2 ? -24 : 28)];
    const color = focusId === i ? "#dd4b20" : "#545551";
    path([start, [start[0] + (i === 0 ? -55 : 55), start[1]], elbow, end], null, color, 1.1 / s, false);
    g.beginPath();
    g.arc(...start, 4.5 / s, 0, Math.PI * 2);
    g.fillStyle = color;
    g.fill();
    g.lineWidth = 1.5 / s;
    g.strokeStyle = "white";
    g.stroke();
  });
}

function drawStudio(scene) {
  const { active, caption, reverse, output, off } = scene;
  const [g, w, h] = drawStart(),
    mint = "#adf7db";
  const s = Math.min(w / 1270, h / 345, 1.58),
    cy = h * 0.453;
  g.translate(0, cy);
  g.scale(s, s);
  const centers = [0.17, 0.5, 0.83].map((p) => (p * w) / s);
  const line = (x, y, X, Y, col, width = 1) => {
    g.beginPath();
    g.moveTo(x, y);
    g.lineTo(X, Y);
    g.strokeStyle = col;
    g.lineWidth = width;
    g.stroke();
  };
  const rect = (x, y, b, d, r, fill, stroke, width = 1) => {
    g.beginPath();
    g.roundRect(x, y, b, d, r);
    if (fill) {
      g.fillStyle = fill;
      g.fill();
    }
    if (stroke) {
      g.strokeStyle = stroke;
      g.lineWidth = width;
      g.stroke();
    }
  };
  const dot = (x, y, r, c) => {
    g.beginPath();
    g.arc(x, y, r, 0, Math.PI * 2);
    g.fillStyle = c;
    g.fill();
  };
  const trace = (left, right, on, caption) => {
    let color = on ? mint : "#748580";
    line(left, 0, right, 0, color, 1.5);
    const pos = Math.min(1, (performance.now() - playback.started) / 2300);
    if (on) {
      g.save();
      g.shadowBlur = 14;
      g.shadowColor = mint;
      dot(left + (right - left) * (playback.timer ? (reverse ? 1 - pos : pos) : 0.59), 0, 4, mint);
      g.restore();
    }
    for (const x of [left, right]) {
      dot(x, 0, 4.7, color);
      dot(x, 0, 2.4, "#0e1917");
    }
    if (w > 650) {
      g.fillStyle = color;
      g.textAlign = "center";
      g.font = "13px Consolas";
      g.fillText(caption, (left + right) / 2, -16, right - left - 12);
    }
  };
  trace(centers[0] + 103, centers[1] - 148, active === 0, active === 0 ? caption : "");
  trace(centers[1] + 148, centers[2] - 121, active === 2, active === 2 ? caption : "");
  centers.forEach((cx, i) => {
    g.save();
    g.translate(cx, 0);
    const lit = i === active,
      border = lit ? mint : "#869693",
      dim = lit ? "#598673" : "#4a5855";
    if (lit) {
      const glow = g.createRadialGradient(0, 0, 42, 0, 0, 192);
      glow.addColorStop(0, "#62f9cb21");
      glow.addColorStop(1, "#62f9cb00");
      g.fillStyle = glow;
      g.fillRect(-195, -195, 390, 390);
      const a = [128, 177, 150][i],
        b = [94, 65, 101][i];
      for (let x of [-1, 1])
        for (let y of [-1, 1]) {
          line(a * x, b * y, (a - 14) * x, b * y, border);
          line(a * x, b * y, a * x, (b - 14) * y, border);
        }
    }
    const grad = g.createLinearGradient(0, -65, 0, 65);
    grad.addColorStop(0, "#303a3a");
    grad.addColorStop(1, "#101617");
    if (i === 0) {
      rect(-103, -67, 206, 134, 9, grad, border, 1.6);
      rect(-90, -55, 180, 110, 2, "#121918", dim);
      for (let j = 0; j < 3; j++) line(-74, -37 + 3 * j, -64, -37 + 3 * j, border);
      line(-54, -34, -16, -34, dim, 3);
      dot(70, -33, 2, border);
      for (let j = 0; j < 2; j++) {
        rect(
          -74 + 77 * j,
          -15,
          69,
          48,
          3,
          j === scene.button ? "#304943" : "#222c2b",
          j === scene.button ? mint : dim,
        );
        const x = -40 + 77 * j;
        dot(x, 8, 7, j === scene.button ? mint : dim);
        dot(x, 8, 4, "#192422");
      }
    } else if (i === 1) {
      rect(-148, -34, 296, 68, 4, grad, border, 1.7);
      for (let x of [-139, 139])
        for (let y of [-24, 24]) {
          dot(x, y, 3.8, dim);
          dot(x, y, 2, "#060e0e");
        }
      rect(-124, -27, 248, 54, 1, "#121a1a", dim);
      for (let j = 0; j < 21; j++) line(-110 + 4 * j, -13, -110 + 4 * j, 13, "#445654", 1.8);
      for (let row = 0; row < 2; row++)
        for (let j = 0; j < 5; j++)
          rect(-8 + j * 14, -10 + row * 14, 7, 5, 1, !row && j < 3 ? mint : "#405551");
      rect(75, -12, 33, 24, 2, "#222f2d", border);
      rect(81, -6, 21, 11, 1, "#0b1111", dim);
      for (let j = 0; j < 6; j++) line(84 + 3 * j, 1, 84 + 3 * j, 5, dim);
    } else {
      rect(-121, -76, 242, 141, 3, "#121b1b", border, 1.7);
      rect(-115, -70, 230, 129, 1, "#172222", dim);
      if (!off) {
        g.save();
        g.clip();
        for (let j = 0; j < 24; j++) {
          g.beginPath();
          for (let x = -115; x <= 115; x += 3) {
            const y = 9 + Math.sin(0.021 * x + j * 0.092) * 27 + Math.cos(0.051 * x - 0.74) * 6 + j * 1.5;
            g.lineTo(x, y);
          }
          g.strokeStyle = lit ? "#93ebcda8" : "#87b1a393";
          g.lineWidth = 1;
          g.stroke();
        }
        g.restore();
        g.font = "13px Consolas";
        g.fillStyle = border;
        g.textAlign = "left";
        g.fillText(output, -102, -46);
      }
      rect(-16, 65, 32, 14, 1, "#182321", dim);
      rect(-56, 79, 112, 4, 1, "#243430", border);
    }
    g.restore();
  });
  if (playback.timer && !matchMedia("(prefers-reduced-motion: reduce)").matches)
    playback.frame = requestAnimationFrame(() => drawStudio(scene));
}

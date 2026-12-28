import { runRange, time, scaleRange, intersects, channelRange } from "./data.js";
import { type } from "./ui.js";

function markOutside(c, w, r, bounds, y, h) {
  const a = Math.max(0, Math.min(w, position(bounds[0], r, w)));
  const z = Math.max(0, Math.min(w, position(bounds[1], r, w)));
  c.fillStyle = "#a0afc02b";
  c.fillRect(0, y, a, h);
  c.fillRect(z, y, w - z, h);
}
const colors = ["#e64354", "#efa909", "#8798b2", "#844acf", "#2474e3", "#15936e", "#52698b"];
const widthOf = ([a, z]) => Number(z - a);
function position(t, r, w) {
  return (Number(t - r[0]) / widthOf(r)) * w;
}
function instant(x, r, w) {
  return r[0] + BigInt(Math.round((x / w) * widthOf(r)));
}
function axis(c, r, w, h) {
  const count = Math.max(1, Math.floor(w / (widthOf(r) < 6e10 ? 260 : 148)));
  c.font = "11px system-ui";
  c.fillStyle = "#667d9d";
  for (let i = 0; i <= count; i++) {
    const x = Math.round((w * i) / count);
    c.setLineDash([3, 4]);
    c.strokeStyle = "#dfe6f2";
    c.beginPath();
    c.moveTo(x + 0.5, 0);
    c.lineTo(x + 0.5, h);
    c.stroke();
    c.setLineDash([]);
    const text = time(i === count ? r[1] - 1n : instant(x, r, w));
    c.textAlign = i === count ? "right" : i === 0 ? "left" : "center";
    const seconds = widthOf(r) / 1e9;
    c.fillText(
      seconds > 86400 * 3
        ? text.slice(0, 10)
        : seconds >= 86400
          ? text.slice(5, 16)
          : seconds >= 60
            ? text.slice(11, 19)
            : text.slice(11),
      x,
      h + 17,
    );
  }
  c.textAlign = "left";
}
function surface(el, h, paint) {
  const canvas = el.querySelector("canvas"),
    c = canvas.getContext("2d");
  const draw = (range) => {
    const w = el.clientWidth,
      dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = w * dpr;
    canvas.height = (h + 26) * dpr;
    canvas.style.height = h + 26 + "px";
    c.scale(dpr, dpr);
    if (w) paint(c, range, w, h);
  };
  return draw;
}
function gestures(el, range, extent, draw, commit, click, hover) {
  let down, next, frame, timer;
  const shade = el.querySelector(".selection");
  const px = (e) => Math.max(0, Math.min(el.clientWidth, e.clientX - el.getBoundingClientRect().left));
  function preview(r) {
    next = r;
    if (!frame)
      frame = requestAnimationFrame(() => {
        frame = null;
        if (next) draw(next);
      });
  }
  function finish(r) {
    clearTimeout(timer);
    next = null;
    if (el.isConnected) commit(r);
  }
  function pan(x) {
    const start = down.base[0] + BigInt(Math.round(((down.x - x) * widthOf(down.base)) / el.clientWidth));
    const width = down.base[1] - down.base[0];
    const left = start < extent[0] ? extent[0] : start + width > extent[1] ? extent[1] - width : start;
    return [left, left + width];
  }
  el.onpointerdown = (e) => {
    if (e.button !== 0) return;
    clearTimeout(timer);
    down = { x: px(e), base: next || range, select: e.shiftKey, id: e.pointerId };
    el.setPointerCapture(e.pointerId);
    hover?.();
  };
  el.onpointermove = (e) => {
    if (!down) {
      hover?.(px(e), e.clientY - el.getBoundingClientRect().top);
      return;
    }
    if (e.pointerId !== down.id) return;
    const x = px(e);
    if (down.select) {
      shade.hidden = false;
      shade.style.left = Math.min(x, down.x) + "px";
      shade.style.width = Math.abs(x - down.x) + "px";
    } else preview(pan(x));
  };
  el.onpointerleave = () => hover?.();
  el.onpointercancel = () => {
    down = next = null;
    shade.hidden = true;
    draw(range);
  };
  el.onpointerup = (e) => {
    if (!down || down.id !== e.pointerId) return;
    const x = px(e),
      l = Math.min(x, down.x),
      r = Math.max(x, down.x),
      w = el.clientWidth;
    const base = down.base,
      select = down.select,
      moved = pan(x);
    down = null;
    shade.hidden = true;
    next = null;
    if (r - l < 4) {
      draw(range);
      click?.(x, e.clientY - el.getBoundingClientRect().top);
      return;
    }
    if (!select) return finish(moved);
    let a = instant(l, base, w),
      z = instant(r, base, w);
    if (z > a) finish([a, z]);
    else draw(range);
  };
  el.addEventListener(
    "wheel",
    (e) => {
      if (!e.shiftKey || down) return;
      e.preventDefault();
      const delta = e.deltaY || e.deltaX;
      preview(
        scaleRange(
          next || range,
          extent,
          Math.exp(Math.sign(delta) * Math.min(0.6, Math.abs(delta) * 0.008)),
          px(e) / el.clientWidth,
        ),
      );
      clearTimeout(timer);
      timer = setTimeout(() => {
        if (next) finish(next);
      }, 120);
    },
    { passive: false },
  );
}
export const canvas = () =>
  '<canvas></canvas><div class="selection" hidden></div><div class="cursor" hidden></div><div class="readout" hidden></div>';
function cursor(el, x, text) {
  const line = el.querySelector(".cursor"),
    tip = el.querySelector(".readout");
  line.hidden = tip.hidden = x == null;
  if (x != null) {
    line.style.left = x + "px";
    tip.textContent = text;
  }
}
export function overviewPlot(el, m, v, count, commit, locate) {
  const bands = m.bands
    .slice(0, count)
    .map((list) => list.filter((s) => !v.focus.length || v.focus.includes(s.n)));
  const draw = surface(el, count * 30, (c, r, w, h) => {
    axis(c, r, w, h);
    bands.forEach((parts, k) => {
      const y = k * 30 + 4;
      c.fillStyle = "#f4f7fc";
      c.fillRect(0, y, w, 17);
      if (k >= 3) markOutside(c, w, r, runRange(m.run), y, 17);
      // At most one contribution from each channel at a pixel, even with overlaps.
      const counts = new Int32Array(w + 1),
        ends = new Map();
      for (const s of parts) {
        if (!intersects(s.r, r)) continue;
        const a = Math.max(0, Math.floor(position(s.r[0], r, w))),
          z = Math.min(w, Math.max(a + 1, Math.ceil(position(s.r[1], r, w))));
        if (!ends.has(s.n)) ends.set(s.n, []);
        ends.get(s.n).push([Math.min(w - 1, a), z]);
      }
      for (const spans of ends.values()) {
        let prev = 0;
        for (const [a, z] of spans.sort((x, y) => x[0] - y[0])) {
          if (z <= prev) continue;
          counts[Math.max(prev, a)]++;
          counts[z]--;
          prev = z;
        }
      }
      c.fillStyle = colors[k];
      let n = 0;
      for (let i = 0; i < w; i++) {
        n += counts[i] | 0;
        if (n) {
          c.globalAlpha =
            (v.filters.length && !v.filters.includes(k) ? 0.42 : 1) *
            (0.41 + (0.59 * Math.log(n)) / Math.log(Math.max(2, v.focus.length || m.names.length)));
          c.fillRect(i, y, 1, 17);
        }
      }
      c.globalAlpha = 1;
    });
    if (v.spot) {
      c.fillStyle = "#123973";
      c.fillRect(position(v.spot.t, r, w), 0, 1.5, h);
    }
  });
  function hit(x, y) {
    const k = Math.floor(y / 30),
      w = el.clientWidth,
      t = instant(x, v.range, w);
    const a = instant(Math.max(0, x - 2), v.range, w),
      z = instant(Math.min(w, x + 2), v.range, w);
    const range = [a, z <= a ? a + 1n : z];
    return { k, t, range, names: new Set(bands[k]?.filter((s) => intersects(s.r, range)).map((s) => s.n)) };
  }
  draw(v.range);
  gestures(
    el,
    v.range,
    m.extent,
    draw,
    commit,
    (x, y) => {
      const h = hit(x, y);
      if (h.k < count) locate(h);
    },
    (x, y) => {
      if (x == null) return cursor(el);
      const h = hit(x, y);
      cursor(
        el,
        x,
        time(h.t) + " UTC" + (h.k < count ? " · " + type[h.k] + " · " + h.names.size + " 通道" : ""),
      );
    },
  );
}
function nearest(points, t) {
  if (!points.length || t < points[0][0] || t > points.at(-1)[0]) return "—";
  let l = 0,
    h = points.length - 1;
  while (l < h) {
    let mid = (l + h) >> 1;
    if (points[mid][0] < t) l = mid + 1;
    else h = mid;
  }
  const i = l && t - points[l - 1][0] < points[l][0] - t ? l - 1 : l;
  return points[i][1] ?? "—";
}
const display = (x) => (typeof x === "number" ? String(+x.toPrecision(6)) : String(x));
export function waves(entries, m, v, commit) {
  function drawAll(r) {
    for (const e of entries) e.draw?.(r);
  }
  function hover(x) {
    for (const e of entries) {
      if (x == null || !e.points) {
        cursor(e.el);
        continue;
      }
      const t = instant(x, v.zoom, e.el.clientWidth);
      cursor(
        e.el,
        x,
        time(t) +
          " · 遥测 " +
          display(nearest(e.points, t)) +
          (e.scores?.some((pt) => pt[1] != null) && v.scores
            ? "　评分 " + display(nearest(e.scores, t)) + "　阈值 " + display(e.cut ?? "—")
            : ""),
      );
    }
  }
  for (const e of entries) {
    const { el, n } = e;
    const parts = m.byChannel.get(n);
    const scored = !!channelRange(m.run, n);
    e.draw = surface(el, scored ? 190 : 112, (c, r, w, h) => {
      axis(c, r, w, h);
      const ht = scored ? h / 2 : h;
      if (scored) {
        markOutside(c, w, r, channelRange(m.run, n), ht, ht);
        c.fillStyle = "#dce4f1";
        c.fillRect(0, ht, w, 1);
      }
      const last = [-1, -1];
      for (const s of parts) {
        if (!intersects(s.r, r) || (s.k >= 3 && (!scored || (s.k === 5 && !v.correct)))) continue;
        const a = Math.max(0, position(s.r[0], r, w)),
          z = Math.min(w, position(s.r[1], r, w));
        const i = +(s.k >= 3),
          y = i * ht;
        c.fillStyle = colors[s.k];
        c.globalAlpha = 0.15;
        c.fillRect(a, y, Math.max(2, z - a), ht);
        c.globalAlpha = 0.84;
        const text = type[s.k];
        if (a > last[i] && z - a > c.measureText(text).width + 16) {
          c.fillText(text, a + 6, y + 15);
          last[i] = z;
        }
        c.globalAlpha = 1;
      }
      function line(points, y, color, title, cut) {
        const values = points.filter((pt) => pt[1] != null).map((pt) => Number(pt[1]));
        const hasValues = values.length > 0;
        if (cut != null) values.push(cut);
        let min = Infinity,
          max = -Infinity;
        for (const x of values) {
          min = Math.min(min, x);
          max = Math.max(max, x);
        }
        const yy = (x) => y + ht - 11 - (max === min ? 0.5 : (x - min) / (max - min)) * (ht - 49);
        c.fillStyle = color;
        c.font = "bold 12px system-ui";
        c.fillText(title, 6, y + 29);
        if (cut != null) {
          c.strokeStyle = "#e6ad00";
          c.setLineDash([6, 4]);
          c.beginPath();
          c.moveTo(0, yy(cut));
          c.lineTo(w, yy(cut));
          c.stroke();
          c.setLineDash([]);
          c.fillStyle = "#987000";
          c.fillText("阈值 " + display(cut), 68, y + 29);
        }
        if (!hasValues) {
          c.fillText("此范围无有效样本", w * 0.45, y + ht * 0.65);
          return;
        }
        c.lineWidth = 1.7;
        c.strokeStyle = color;
        c.beginPath();
        let prev;
        const gaps = parts.filter((s) => s.k === 2).map((s) => s.r);
        for (const [t, value] of points) {
          if (value == null) {
            prev = null;
            continue;
          }
          const x = position(t, r, w),
            py = yy(Number(value));
          if (!prev || gaps.some((g) => intersects(g, [prev.t, t + 1n]))) {
            c.moveTo(x, py);
            c.lineTo(x + 0.7, py);
          } else {
            if (!y && e.discrete) c.lineTo(x, prev.y);
            c.lineTo(x, py);
          }
          prev = { t, y: py };
        }
        c.stroke();
        c.lineWidth = 1;
      }
      if (e.points) {
        line(e.points, 0, "#1558ee", "遥测值");
        if (scored) {
          if (v.scores && e.scores?.some((pt) => pt[1] != null))
            line(e.scores, ht, "#006c66", "异常评分", e.cut);
          else {
            c.fillStyle = "#52677e";
            c.fillText("告警区间", 6, ht + 34);
          }
        }
      } else {
        c.fillStyle = "#596d87";
        c.fillText(e.error || "正在读取波形…", 20, ht / 2);
      }
    });
    e.draw(v.zoom);
    gestures(el, v.zoom, m.extent, drawAll, commit, (x) => hover(x), hover);
  }
}

(() => {
  "use strict";

  const data = window.VERS_DATA || [];
  const stats = window.VERS_STATS || { ratings: [] };
  const byId = new Map(data.map((item) => [item.id, item]));
  const $ = (selector) => document.querySelector(selector);
  const $$ = (selector) => [...document.querySelectorAll(selector)];
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const canvas = $("#field");
  const ctx = canvas.getContext("2d", { alpha: false });

  const COLORS = {
    payment: "#ff7657",
    reliability: "#91b9d0",
    shift: "#c8b995",
    counter: "#d8e5dc"
  };
  const CATEGORY_ZH = {
    payment: "付费边界",
    reliability: "交付可靠性",
    shift: "产品转向",
    counter: "反向证据"
  };

  let width = 0;
  let height = 0;
  let dpr = 1;
  let currentId = data[0]?.id;
  let selected = [];
  let route = null;
  let toastTimer = 0;
  let lastFrame = performance.now();
  let elapsed = 0;
  let hoveredId = null;
  let raf = 0;
  let lensMode = "field";
  let lensTransition = null;
  let speaking = false;

  const camera = { x: 0, y: 0, zoom: 0.65 };
  const target = { x: 0, y: 0, zoom: 0.65 };
  const pointers = new Map();
  let drag = null;
  let pinch = null;
  let velocity = { x: 0, y: 0 };

  function viewport() {
    const mobile = width <= 850;
    return {
      mobile,
      ox: mobile ? width * 0.5 : width * 0.285,
      oy: mobile ? height * 0.285 : height * 0.49,
      initialZoom: mobile ? Math.max(0.25, Math.min(0.38, width / 1060)) : Math.max(0.48, Math.min(0.73, width / 2050))
    };
  }

  function resize() {
    const previous = viewport();
    width = window.innerWidth;
    height = window.innerHeight;
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    canvas.style.width = `${width}px`;
    canvas.style.height = `${height}px`;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const next = viewport();
    if (previous.mobile !== next.mobile || !resize.ready) {
      resetCamera(false);
      resize.ready = true;
    }
  }

  function dateValue(item) {
    const [day, month, year] = item.date.split(".").map(Number);
    return Date.UTC(year, month - 1, day);
  }

  const timeExtent = data.reduce((extent, item) => ({
    min: Math.min(extent.min, dateValue(item)),
    max: Math.max(extent.max, dateValue(item))
  }), { min: Infinity, max: -Infinity });

  function layoutBase(item, mode = lensMode) {
    if (mode === "time") {
      const lanes = { payment: -270, reliability: -65, shift: 140, counter: 335 };
      const ratio = (dateValue(item) - timeExtent.min) / Math.max(1, timeExtent.max - timeExtent.min);
      return { x: -700 + ratio * 1400, y: lanes[item.category] };
    }
    if (mode === "rating") {
      const group = data.filter((other) => other.rating === item.rating && other.category === item.category);
      const index = group.indexOf(item);
      return { x: (item.rating - 3) * 310, y: (index - (group.length - 1) / 2) * 92 };
    }
    return { x: item.x, y: item.y };
  }

  function transitionProgress(time = elapsed) {
    if (!lensTransition) return 1;
    const raw = Math.max(0, Math.min(1, (time - lensTransition.start) / lensTransition.duration));
    return 1 - Math.pow(1 - raw, 4);
  }

  function position(item, time = elapsed) {
    let base = layoutBase(item);
    if (lensTransition) {
      const from = lensTransition.fromPositions.get(item.id) || base;
      const to = layoutBase(item, lensTransition.to);
      const t = transitionProgress(time);
      base = { x: from.x + (to.x - from.x) * t, y: from.y + (to.y - from.y) * t };
    }
    if (reduceMotion.matches || lensMode !== "field") return base;
    const seed = data.indexOf(item) * 1.713;
    return {
      x: base.x + Math.sin(time * 0.00022 + seed) * 8,
      y: base.y + Math.cos(time * 0.00018 + seed * 1.4) * 7
    };
  }

  function projectCoordinates(x, y) {
    const view = viewport();
    return { x: view.ox + (x - camera.x) * camera.zoom, y: view.oy + (y - camera.y) * camera.zoom };
  }

  function setLens(mode) {
    if (!["field", "time", "rating"].includes(mode) || mode === lensMode) return;
    const now = performance.now();
    const fromPositions = new Map(data.map((item) => [item.id, position(item, now)]));
    lensTransition = reduceMotion.matches ? null : { fromPositions, fromMode: lensMode, to: mode, start: now, duration: 1050 };
    lensMode = mode;
    if (reduceMotion.matches) lensTransition = null;
    $$('[data-lens]').forEach((button) => {
      const active = button.dataset.lens === mode;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", String(active));
    });
    const notes = {
      field: "主题位置用于阅读，不表示统计距离。",
      time: "16 条展示原声按日期与主题排列。",
      rating: "仅表示 16 条展示原声，非 300 条样本分布。"
    };
    $("#lens-note").textContent = notes[mode];
    resetCamera();
  }

  function project(item) {
    const view = viewport();
    const p = position(item);
    return {
      x: view.ox + (p.x - camera.x) * camera.zoom,
      y: view.oy + (p.y - camera.y) * camera.zoom
    };
  }

  function projectWith(item, cam) {
    const view = viewport();
    const p = position(item);
    return {
      x: view.ox + (p.x - cam.x) * cam.zoom,
      y: view.oy + (p.y - cam.y) * cam.zoom
    };
  }

  function resetCamera(animate = true) {
    const view = viewport();
    target.x = 0;
    target.y = 0;
    target.zoom = lensMode === "field" ? view.initialZoom : view.mobile ? Math.max(0.22, Math.min(0.28, width / 1400)) : Math.max(0.4, Math.min(0.48, width / 3000));
    if (!animate || reduceMotion.matches) Object.assign(camera, target);
  }

  function focusOn(item) {
    const view = viewport();
    if (lensMode === "field") target.zoom = view.mobile ? Math.max(view.initialZoom, 0.39) : Math.max(view.initialZoom, 0.68);
    const base = layoutBase(item);
    target.x = base.x;
    target.y = base.y;
    if (reduceMotion.matches) Object.assign(camera, target);
  }

  function roundedRectPath(context, x, y, w, h, r) {
    const radius = Math.min(r, w / 2, h / 2);
    context.beginPath();
    context.roundRect(x, y, w, h, radius);
  }

  function drawBackground() {
    ctx.fillStyle = "#111923";
    ctx.fillRect(0, 0, width, height);

    const view = viewport();
    const gradient = ctx.createRadialGradient(view.ox, view.oy, 0, view.ox, view.oy, Math.max(width, height) * 0.65);
    gradient.addColorStop(0, "rgba(43,62,76,.22)");
    gradient.addColorStop(0.55, "rgba(17,25,35,.04)");
    gradient.addColorStop(1, "rgba(6,11,17,.36)");
    ctx.fillStyle = gradient;
    ctx.fillRect(0, 0, width, height);

    const spacing = 92 * camera.zoom;
    if (spacing > 24) {
      const startX = ((view.ox - camera.x * camera.zoom) % spacing + spacing) % spacing;
      const startY = ((view.oy - camera.y * camera.zoom) % spacing + spacing) % spacing;
      ctx.fillStyle = "rgba(191,208,216,.10)";
      for (let x = startX; x < width; x += spacing) {
        for (let y = startY; y < height; y += spacing) {
          ctx.fillRect(x - 0.5, y - 0.5, 1, 1);
        }
      }
    }

    ctx.save();
    ctx.strokeStyle = "rgba(184,202,211,.07)";
    ctx.lineWidth = 1;
    ctx.setLineDash([2, 8]);
    ctx.beginPath();
    ctx.moveTo(0, view.oy + 0.5);
    ctx.lineTo(width, view.oy + 0.5);
    ctx.moveTo(view.ox + 0.5, 0);
    ctx.lineTo(view.ox + 0.5, height);
    ctx.stroke();
    ctx.restore();
  }

  function routeCurve(points) {
    if (points.length < 2) return;
    ctx.beginPath();
    ctx.moveTo(points[0].x, points[0].y);
    for (let i = 1; i < points.length - 1; i++) {
      const mx = (points[i].x + points[i + 1].x) / 2;
      const my = (points[i].y + points[i + 1].y) / 2;
      ctx.quadraticCurveTo(points[i].x, points[i].y, mx, my);
    }
    const last = points[points.length - 1];
    ctx.lineTo(last.x, last.y);
  }

  function drawAxes() {
    let alpha = lensMode === "field" ? 0 : 1;
    if (lensTransition) {
      const t = transitionProgress();
      alpha = lensMode === "field" ? 1 - t : t;
    }
    if (alpha <= 0.01) return;
    ctx.save();
    ctx.globalAlpha = alpha * 0.7;
    ctx.lineWidth = 1;
    ctx.font = "8px -apple-system, BlinkMacSystemFont, sans-serif";
    if (lensMode === "time" || lensTransition?.fromMode === "time") {
      const lanes = [["PRIX", -270], ["FIABILITÉ", -65], ["PRODUCT SHIFT", 140], ["CONTRE-SIGNAL", 335]];
      ctx.strokeStyle = "rgba(145,185,208,.14)";
      ctx.setLineDash([2, 8]);
      lanes.forEach(([label, y]) => {
        const a = projectCoordinates(-790, y);
        const b = projectCoordinates(790, y);
        ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
        ctx.fillStyle = "rgba(153,163,171,.58)";
        ctx.fillText(label, a.x, a.y - 15);
      });
      [["18 SEP", -700], ["14 NOV", 700]].forEach(([label, x]) => {
        const p = projectCoordinates(x, -455);
        ctx.fillStyle = "rgba(233,229,220,.65)";
        ctx.fillText(label, p.x - 12, p.y);
      });
    } else {
      for (let rating = 1; rating <= 5; rating++) {
        const x = (rating - 3) * 310;
        const top = projectCoordinates(x, -430);
        const bottom = projectCoordinates(x, 430);
        ctx.strokeStyle = "rgba(145,185,208,.12)";
        ctx.setLineDash([2, 8]);
        ctx.beginPath(); ctx.moveTo(top.x, top.y); ctx.lineTo(bottom.x, bottom.y); ctx.stroke();
        ctx.fillStyle = "rgba(233,229,220,.7)";
        ctx.fillText(`${rating} ★`, top.x - 8, top.y - 18);
        const count = data.filter((item) => item.rating === rating).length;
        ctx.fillStyle = "rgba(153,163,171,.5)";
        ctx.fillText(`n=${count}`, bottom.x - 8, bottom.y + 18);
      }
    }
    ctx.restore();
  }

  function drawConnections() {
    const points = selected.map((id) => projectWith(byId.get(id), camera));
    if (currentId && !selected.includes(currentId)) {
      const current = project(byId.get(currentId));
      const nearest = data
        .filter((item) => item.id !== currentId)
        .map((item) => ({ item, p: project(item) }))
        .sort((a, b) => Math.hypot(a.p.x - current.x, a.p.y - current.y) - Math.hypot(b.p.x - current.x, b.p.y - current.y))
        .slice(0, 2);
      ctx.save();
      ctx.strokeStyle = "rgba(160,184,196,.10)";
      ctx.lineWidth = 1;
      ctx.setLineDash([2, 7]);
      nearest.forEach(({ p }) => {
        ctx.beginPath();
        ctx.moveTo(current.x, current.y);
        ctx.lineTo(p.x, p.y);
        ctx.stroke();
      });
      ctx.restore();
    }

    if (points.length < 2) return;
    ctx.save();
    routeCurve(points);
    ctx.strokeStyle = "rgba(255,118,87,.17)";
    ctx.lineWidth = 7;
    ctx.stroke();
    routeCurve(points);
    ctx.strokeStyle = "rgba(255,153,126,.82)";
    ctx.lineWidth = 1.2;
    ctx.setLineDash([5, 7]);
    ctx.lineDashOffset = reduceMotion.matches ? 0 : -elapsed * 0.012;
    ctx.stroke();
    ctx.restore();

    if (!reduceMotion.matches) {
      const a = points[0];
      const b = points[points.length - 1];
      const t = (elapsed * 0.00008) % 1;
      const x = a.x + (b.x - a.x) * t;
      const y = a.y + (b.y - a.y) * t - Math.sin(t * Math.PI) * 24;
      ctx.fillStyle = "rgba(255,205,185,.9)";
      ctx.beginPath();
      ctx.arc(x, y, 1.8, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  function isCovered(p) {
    if (width <= 850) return p.y > height - Math.min(455, height * 0.57);
    return p.x > width * 0.49 && p.y > height * 0.16 && p.y < height * 0.84;
  }

  function drawNode(item, index) {
    const p = project(item);
    if (p.x < -80 || p.x > width + 80 || p.y < -80 || p.y > height + 80) return;
    const active = item.id === currentId;
    const chosen = selected.includes(item.id);
    const hovered = item.id === hoveredId;
    const color = COLORS[item.category];
    const radius = active ? 6 : chosen ? 5 : 3.2;

    if (active || chosen) {
      const glow = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, active ? 54 : 35);
      glow.addColorStop(0, `${color}38`);
      glow.addColorStop(1, `${color}00`);
      ctx.fillStyle = glow;
      ctx.beginPath();
      ctx.arc(p.x, p.y, active ? 54 : 35, 0, Math.PI * 2);
      ctx.fill();
    }

    ctx.save();
    ctx.translate(p.x, p.y);
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = active ? 1.4 : 1;
    if (active) {
      const pulse = reduceMotion.matches ? 0 : (Math.sin(elapsed * 0.002) + 1) * 2;
      ctx.globalAlpha = 0.42;
      ctx.beginPath();
      ctx.arc(0, 0, 15 + pulse, 0, Math.PI * 2);
      ctx.stroke();
      ctx.globalAlpha = 1;
      ctx.beginPath();
      ctx.arc(0, 0, 25 + pulse, 0, Math.PI * 2);
      ctx.strokeStyle = `${color}40`;
      ctx.stroke();
      ctx.strokeStyle = color;
    }

    if (item.category === "counter") {
      ctx.rotate(Math.PI / 4);
      ctx.fillRect(-radius, -radius, radius * 2, radius * 2);
    } else if (item.category === "reliability") {
      ctx.fillRect(-radius, -radius, radius * 2, radius * 2);
    } else if (item.category === "shift") {
      ctx.beginPath();
      ctx.moveTo(0, -radius - 1);
      ctx.lineTo(radius + 1, radius);
      ctx.lineTo(-radius - 1, radius);
      ctx.closePath();
      ctx.fill();
    } else {
      ctx.beginPath();
      ctx.arc(0, 0, radius, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();

    if (active || chosen || hovered || (!viewport().mobile && camera.zoom > 0.66 && index % 3 === 0)) {
      const showFull = active || chosen || hovered;
      const text = showFull ? item.label : `${String(index + 1).padStart(2, "0")} · ${CATEGORY_ZH[item.category]}`;
      ctx.font = `${active ? 10 : 8}px -apple-system, BlinkMacSystemFont, sans-serif`;
      const textWidth = ctx.measureText(text).width;
      const lx = p.x + 17;
      const ly = p.y - 14;
      if (!isCovered({ x: lx, y: ly }) && lx + textWidth < width - 15) {
        ctx.fillStyle = active || chosen ? "rgba(233,229,220,.9)" : "rgba(153,163,171,.64)";
        ctx.fillText(text, lx, ly);
        if (chosen) {
          ctx.fillStyle = color;
          ctx.font = "8px -apple-system, BlinkMacSystemFont, sans-serif";
          ctx.fillText(`0${selected.indexOf(item.id) + 1}`, lx, ly + 13);
        }
      }
    }
  }

  function drawFrame(now) {
    const dt = Math.min(34, now - lastFrame);
    lastFrame = now;
    elapsed = now;

    if (!drag && !pinch && !reduceMotion.matches && Math.hypot(velocity.x, velocity.y) > 0.03) {
      target.x += velocity.x * dt * 0.8;
      target.y += velocity.y * dt * 0.8;
      velocity.x *= Math.pow(0.88, dt / 16.67);
      velocity.y *= Math.pow(0.88, dt / 16.67);
    }

    const ease = reduceMotion.matches ? 1 : 1 - Math.pow(0.82, dt / 16.67);
    camera.x += (target.x - camera.x) * ease;
    camera.y += (target.y - camera.y) * ease;
    camera.zoom += (target.zoom - camera.zoom) * ease;

    drawBackground();
    drawAxes();
    drawConnections();
    data.forEach(drawNode);
    if (lensTransition && transitionProgress(now) >= 1) lensTransition = null;
    raf = requestAnimationFrame(drawFrame);
  }

  function nearestNode(x, y) {
    let nearest = null;
    let distance = 30;
    data.forEach((item) => {
      const p = project(item);
      const d = Math.hypot(p.x - x, p.y - y);
      if (d < distance) {
        nearest = item;
        distance = d;
      }
    });
    return nearest;
  }

  function pointerDistance() {
    const pts = [...pointers.values()];
    return pts.length > 1 ? Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y) : 0;
  }

  canvas.addEventListener("pointerdown", (event) => {
    canvas.setPointerCapture(event.pointerId);
    pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
    velocity = { x: 0, y: 0 };
    if (pointers.size === 2) {
      pinch = { distance: pointerDistance(), zoom: target.zoom };
      drag = null;
    } else if (pointers.size === 1) {
      drag = {
        id: event.pointerId,
        startX: event.clientX,
        startY: event.clientY,
        lastX: event.clientX,
        lastY: event.clientY,
        lastTime: performance.now(),
        moved: false
      };
    }
  });

  canvas.addEventListener("pointermove", (event) => {
    if (pointers.has(event.pointerId)) pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (pinch && pointers.size >= 2) {
      const nextZoom = Math.max(0.2, Math.min(1.8, pinch.zoom * pointerDistance() / Math.max(1, pinch.distance)));
      target.zoom = nextZoom;
      return;
    }
    if (drag && drag.id === event.pointerId) {
      const dx = event.clientX - drag.lastX;
      const dy = event.clientY - drag.lastY;
      const now = performance.now();
      const dt = Math.max(8, now - drag.lastTime);
      if (Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) > 5) drag.moved = true;
      if (drag.moved) {
        canvas.classList.add("is-dragging");
        target.x -= dx / target.zoom;
        target.y -= dy / target.zoom;
        velocity = { x: -dx / target.zoom / dt, y: -dy / target.zoom / dt };
        if (reduceMotion.matches) Object.assign(camera, target);
      }
      drag.lastX = event.clientX;
      drag.lastY = event.clientY;
      drag.lastTime = now;
    } else if (event.pointerType === "mouse") {
      hoveredId = nearestNode(event.clientX, event.clientY)?.id || null;
      canvas.style.cursor = hoveredId ? "pointer" : "grab";
    }
  });

  function endPointer(event) {
    const wasClick = drag && drag.id === event.pointerId && !drag.moved && pointers.size === 1;
    if (wasClick) {
      const item = nearestNode(event.clientX, event.clientY);
      if (item) selectSignal(item.id);
    }
    pointers.delete(event.pointerId);
    if (pointers.size < 2) pinch = null;
    if (pointers.size === 0) {
      drag = null;
      canvas.classList.remove("is-dragging");
    } else {
      const [id, p] = [...pointers.entries()][0];
      drag = { id, startX: p.x, startY: p.y, lastX: p.x, lastY: p.y, lastTime: performance.now(), moved: true };
    }
  }
  canvas.addEventListener("pointerup", endPointer);
  canvas.addEventListener("pointercancel", endPointer);
  canvas.addEventListener("pointerleave", () => { hoveredId = null; });

  canvas.addEventListener("wheel", (event) => {
    event.preventDefault();
    const view = viewport();
    const oldZoom = target.zoom;
    const nextZoom = Math.max(0.2, Math.min(1.8, oldZoom * Math.exp(-event.deltaY * 0.0012)));
    const worldX = target.x + (event.clientX - view.ox) / oldZoom;
    const worldY = target.y + (event.clientY - view.oy) / oldZoom;
    target.x = worldX - (event.clientX - view.ox) / nextZoom;
    target.y = worldY - (event.clientY - view.oy) / nextZoom;
    target.zoom = nextZoom;
    velocity = { x: 0, y: 0 };
    if (reduceMotion.matches) Object.assign(camera, target);
  }, { passive: false });

  function selectSignal(id, focus = false) {
    if (!byId.has(id)) return;
    stopSpeech();
    currentId = id;
    const item = byId.get(id);
    const index = data.indexOf(item);
    $("#quote-category").textContent = item.label;
    $("#quote-category").style.color = COLORS[item.category];
    $("#quote-index").textContent = `${String(index + 1).padStart(2, "0")} — ${String(data.length).padStart(2, "0")}`;
    $("#quote-fr").textContent = item.fr;
    $("#quote-zh").textContent = item.zh;
    $("#quote-rating").textContent = `${item.rating} / 5 ★`;
    $("#quote-date").textContent = item.date;
    $("#quote-id").textContent = `ID ${item.id}`;
    const panel = $("#quote-panel");
    panel.classList.toggle("is-long", item.fr.length > 165);
    panel.classList.remove("is-entering");
    $(".quote-mask").classList.remove("is-entering");
    void panel.offsetWidth;
    panel.classList.add("is-entering");
    $(".quote-mask").classList.add("is-entering");
    updateSelectionUI();
    if (focus) focusOn(item);
  }

  function updateSelectionUI() {
    const active = selected.includes(currentId);
    const button = $("#signal-toggle");
    button.querySelector("span").textContent = active ? "已连接 · 点击移除" : "连接这个信号";
    button.querySelector("b").textContent = active ? "−" : "＋";
    button.setAttribute("aria-pressed", String(active));

    $$("[data-slot]").forEach((slot, index) => {
      const id = selected[index];
      const item = byId.get(id);
      slot.classList.toggle("is-filled", Boolean(item));
      slot.innerHTML = `<span>${item ? String(index + 1).padStart(2, "0") : String(index + 1).padStart(2, "0")}</span>`;
      slot.title = item ? `${item.label} · 点击阅读` : `等待第 ${index + 1} 个信号`;
      slot.setAttribute("aria-label", item ? `信号 ${index + 1}：${item.label}，点击阅读` : `空信号位置 ${index + 1}`);
      if (item) slot.style.borderColor = COLORS[item.category];
      else slot.style.removeProperty("border-color");
    });

    const build = $("#route-build");
    build.disabled = selected.length !== 3;
    build.querySelector("span").textContent = selected.length === 3 ? "生成实验路径" : selected.length === 0 ? "选择三个信号" : `再连接 ${3 - selected.length} 个信号`;
  }

  function toggleCurrent() {
    if (selected.includes(currentId)) {
      selected = selected.filter((id) => id !== currentId);
      showToast("信号已移出路径");
    } else if (selected.length >= 3) {
      showToast("路径已有三个信号，先移除一个再继续");
      return;
    } else {
      selected.push(currentId);
      showToast(`已连接 ${selected.length} / 3`);
    }
    updateSelectionUI();
  }

  function routeTemplate(items) {
    const counts = items.reduce((acc, item) => {
      acc[item.category] = (acc[item.category] || 0) + 1;
      return acc;
    }, {});
    const nonCounter = items.filter((item) => item.category !== "counter");
    const pool = nonCounter.length ? nonCounter : items;
    const primary = pool.map((item) => item.category).sort((a, b) => (counts[b] || 0) - (counts[a] || 0) || pool.findIndex((i) => i.category === a) - pool.findIndex((i) => i.category === b))[0];
    const hasCounter = Boolean(counts.counter);
    const secondary = [...new Set(pool.map((item) => item.category))].find((category) => category !== primary);

    const templates = {
      payment: {
        title: "让代价在创作之前被理解",
        hypothesis: "用户抗拒的可能不是价格，而是直到交付时才显现的代价。把付费边界前置，或许能保留创作的确定感。",
        experimentTitle: "代价预览 · 导出之前",
        description: "一张可点击的导出确认原型，把价格、受限功能与最终画质放进同一个决定时刻。只验证理解，不预支转化结论。",
        action: "招募 5 名近 30 天制作过视频的法语用户，完成同一段 60 秒短片。以随机顺序体验现有付费墙与前置代价卡，记录他们如何复述限制，以及继续或退出的选择。",
        measure: "主要指标：无需提示即可说清“哪一步收费、会失去什么”的人数。辅助记录犹豫点与退出原因；5 人只用于定位理解断点，不估计转化率。",
        stop: "若至少 3 人仍把免费导出理解为可按原始画质交付，停止继续改写提示文案，回到权益定义与任务流程核查。"
      },
      reliability: {
        title: "把信任留在作品交付之后",
        hypothesis: "信任可能在完成与交付之间流失。用户能接受一次普通故障，却难以接受作品消失、无法回退或无人解释。",
        experimentTitle: "交付保险 · 找回作品",
        description: "一张故障恢复原型，覆盖自动保存、导出前检查、失败原因与可回退版本。验证恢复路径是否可被独立发现。",
        action: "让 5 名法语创作者在原型中遇到一次模拟导出失败。不提供教学，观察他们能否找到最近可用版本、理解失败原因，并重新完成导出。",
        measure: "记录无协助恢复人数、恢复耗时与误触路径；结束后追问他们是否愿意把下一个真实项目交给这套流程。",
        stop: "若至少 3 人找不到恢复入口，或把版本回退理解为覆盖原稿，立即停止视觉优化，重做状态命名与版本层级。"
      },
      shift: {
        title: "剪掉增加价值之外的功能",
        hypothesis: "剪辑、社交与 AI 同时扩张时，功能数量可能开始遮蔽用户最初要完成的任务。问题值得落到一次具体创作，而非态度问卷。",
        experimentTitle: "静默模式 · 只保留创作",
        description: "一个可切换的专注原型，暂时移走推荐流、模板推送与非必要 AI 入口，同时保留用户主动搜索全部功能的能力。",
        action: "邀请 5 名法语用户分别用常规界面与静默模式完成同一创作任务，顺序交叉。记录他们寻找工具、忽略干扰与主动调用 AI 的时刻。",
        measure: "比较任务完成时间、误入口数量与主动功能调用；同时记录静默模式造成的阻碍，避免把“更少”先验地当作更好。",
        stop: "若至少 3 人因入口收敛而无法完成原任务，或完成时间明显增加，停止扩大静默范围，改为治理具体干扰点。"
      },
      counter: {
        title: "先寻找证明我们错了的人",
        hypothesis: "满意用户与摩擦信号同时成立。需要找到产品仍然值得使用的具体条件，才能避免把响亮抱怨误读成整个法国市场。",
        experimentTitle: "反例访谈 · 何时值得",
        description: "围绕一次成功创作展开访谈，还原用户获得价值的时刻、可接受的限制与真正愿意付费的原因。",
        action: "访谈 5 名近期完成过作品的法语用户，其中至少 2 名对产品总体满意。只看最近一次真实项目，不讨论抽象喜好。",
        measure: "整理每位用户的任务、替代方案、价值时刻与容忍边界；寻找跨用户重复出现的条件，同时保留无法归类的叙述。",
        stop: "若成功经历无法还原到具体任务，或 5 人的价值条件完全分散，停止提出统一改进方案，继续补充样本。"
      }
    };

    const result = { ...templates[primary], primary, hasCounter };
    if (secondary === "reliability" && primary === "payment") {
      result.title = "价格被看见，作品也被交付";
      result.hypothesis = "付费边界与导出故障在原声中相互缠绕。只有同时说明代价并守住交付，商业化和信任才不必彼此消耗。";
      result.experimentTitle = "透明导出 · 代价与恢复";
    } else if (secondary === "payment" && primary === "reliability") {
      result.title = "交付失败时，价格成为放大镜";
      result.hypothesis = "可靠性问题会重新定价整个产品。先验证失败后的恢复能力，再讨论用户是否愿意为确定交付付费。";
    } else if (secondary === "shift") {
      result.title = primary === "payment" ? "新增功能之后，代价藏在哪里" : "保留创作，撤回打扰";
      result.hypothesis += " 所选信号还指向产品转向：新增功能必须回到同一次创作任务中接受检验。";
    }
    if (hasCounter) {
      result.hypothesis += " 满意用户被保留在路径里，用来寻找反例与适用边界。";
      result.action += " 样本中保留 2 名总体满意者，主动寻找不成立的情形。";
    }
    return result;
  }

  function buildRoute() {
    if (selected.length !== 3) return;
    const items = selected.map((id) => byId.get(id));
    const content = routeTemplate(items);
    const code = selected.reduce((sum, id) => sum + Number(id.slice(-4)), 0) % 1000;
    route = { ...content, items, code: String(code).padStart(3, "0") };

    $("#route-code").textContent = `ROUTE — ${route.code}`;
    $("#route-title").textContent = route.title;
    $("#route-hypothesis").textContent = route.hypothesis;
    $("#experiment-title").textContent = route.experimentTitle;
    $("#experiment-description").textContent = route.description;
    $("#experiment-action").textContent = route.action;
    $("#experiment-measure").textContent = route.measure;
    $("#experiment-stop").textContent = route.stop;

    const evidence = $("#route-evidence");
    evidence.replaceChildren();
    const note = document.createElement("div");
    note.className = "evidence-note";
    note.innerHTML = "<span>03 条选择证据</span><p>原声决定问题的形状，导读只负责提出假设。16 条展示样本并非随机抽样，不代表法国市场整体。</p>";
    evidence.appendChild(note);
    items.forEach((item, index) => {
      const card = document.createElement("article");
      card.className = "evidence-card";
      const number = document.createElement("span");
      number.className = "evidence-number";
      number.textContent = `0${index + 1}`;
      const body = document.createElement("div");
      const quote = document.createElement("blockquote");
      quote.textContent = item.fr;
      const zh = document.createElement("p");
      zh.textContent = item.zh;
      const meta = document.createElement("small");
      meta.className = "evidence-meta";
      meta.textContent = `${item.label} · ${item.rating}/5 · ${item.date} · APP STORE FR / ${item.id}`;
      body.append(quote, zh, meta);
      card.append(number, body);
      evidence.appendChild(card);
    });

    $("#toast").classList.remove("is-visible");
    document.body.classList.add("is-route-open");
    $("#field-view").hidden = true;
    const view = $("#route-view");
    view.hidden = false;
    view.scrollTop = 0;
    view.classList.remove("is-opening");
    void view.offsetWidth;
    view.classList.add("is-opening");
    $(".signature").hidden = true;
    document.title = `${route.title} — VERS`;
  }

  function backToField() {
    document.body.classList.remove("is-route-open");
    $("#route-view").hidden = true;
    $("#field-view").hidden = false;
    $(".signature").hidden = false;
    document.title = "VERS — Signal field";
  }

  function routeText() {
    if (!route) return "";
    return [
      `VERS / ROUTE ${route.code}`,
      route.title,
      "",
      "假设",
      route.hypothesis,
      "",
      "所选证据（Apple App Store France；展示样本非随机抽样）",
      ...route.items.flatMap((item, index) => [
        `${index + 1}. ${item.fr}`,
        `   ${item.zh}`,
        `   ${item.label} / ${item.rating}星 / ${item.date} / ID ${item.id}`
      ]),
      "",
      `未执行实验：${route.experimentTitle}`,
      route.description,
      "窗口：07 天｜预算：00 €｜样本：05 人",
      `行动：${route.action}`,
      `验证：${route.measure}`,
      `停止条件：${route.stop}`,
      "",
      "边界：这是一条可验证、可证伪的路径，不是已执行研究或市场结论。"
    ].join("\n");
  }

  async function copyRoute() {
    const text = routeText();
    try {
      if (navigator.clipboard && window.isSecureContext && location.protocol !== "file:") await navigator.clipboard.writeText(text);
      else {
        const area = document.createElement("textarea");
        area.value = text;
        area.style.cssText = "position:fixed;opacity:0;pointer-events:none";
        document.body.appendChild(area);
        area.select();
        const ok = document.execCommand("copy");
        area.remove();
        if (!ok) throw new Error("copy failed");
      }
      showToast("路径与证据已复制");
    } catch {
      showToast("浏览器未允许复制，请下载文本");
    }
  }

  function downloadRoute() {
    const blob = new Blob([routeText()], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `VERS-route-${route?.code || "001"}.txt`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    showToast("实验路径已下载");
  }

  function stopSpeech() {
    if ("speechSynthesis" in window) window.speechSynthesis.cancel();
    speaking = false;
    const button = $("#quote-listen");
    if (button) {
      button.classList.remove("is-speaking");
      button.innerHTML = "ÉCOUTER <i>▶</i>";
    }
  }

  function toggleSpeech() {
    if (!("speechSynthesis" in window) || !("SpeechSynthesisUtterance" in window)) {
      showToast("当前浏览器没有可用的系统朗读");
      return;
    }
    if (speaking) { stopSpeech(); return; }
    const item = byId.get(currentId);
    const language = item.id === "14737191254" ? "en-US" : "fr-FR";
    const utterance = new SpeechSynthesisUtterance(item.fr);
    utterance.lang = language;
    utterance.rate = 0.92;
    const voices = window.speechSynthesis.getVoices();
    const voice = voices.find((candidate) => candidate.lang === language) || voices.find((candidate) => candidate.lang.startsWith(language.slice(0, 2)));
    if (voice) utterance.voice = voice;
    const button = $("#quote-listen");
    utterance.onstart = () => {
      speaking = true;
      button.classList.add("is-speaking");
      button.innerHTML = "ARRÊTER <i>■</i>";
    };
    utterance.onend = utterance.onerror = () => stopSpeech();
    window.speechSynthesis.speak(utterance);
  }

  function renderProfile() {
    const container = $("#rating-bars");
    container.replaceChildren();
    stats.ratings.forEach(({ rating, count }) => {
      const row = document.createElement("div");
      row.className = "rating-row";
      const label = document.createElement("span");
      label.textContent = `${rating} ★`;
      const track = document.createElement("div");
      track.className = "rating-track";
      const bar = document.createElement("i");
      bar.style.setProperty("--bar", `${count / stats.sample * 100}%`);
      track.appendChild(bar);
      const value = document.createElement("b");
      value.textContent = count;
      row.append(label, track, value);
      container.appendChild(row);
    });
  }

  function openProfile() {
    stopSpeech();
    renderProfile();
    $("#profile-dialog").showModal();
  }

  function showToast(message) {
    const toast = $("#toast");
    toast.textContent = message;
    toast.classList.add("is-visible");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove("is-visible"), 2300);
  }

  function normalize(value) {
    return value.toLocaleLowerCase("fr").normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  }

  function renderSearch(query = "") {
    const q = normalize(query.trim());
    const matches = data.filter((item) => normalize(`${item.fr} ${item.zh} ${item.label} ${item.category} ${CATEGORY_ZH[item.category]} ${item.id}`).includes(q));
    const results = $("#search-results");
    results.replaceChildren();
    if (!matches.length) {
      const empty = document.createElement("p");
      empty.className = "search-empty";
      empty.textContent = "没有找到对应信号。试试 prix、付费、bug 或 IA。";
      results.appendChild(empty);
      return;
    }
    matches.forEach((item) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "search-result";
      const number = document.createElement("span");
      number.textContent = String(data.indexOf(item) + 1).padStart(2, "0");
      const content = document.createElement("div");
      const fr = document.createElement("p");
      fr.textContent = item.fr;
      const meta = document.createElement("small");
      meta.textContent = `${item.label} · ${item.rating}/5 · ${item.date}`;
      content.append(fr, meta);
      const arrow = document.createElement("i");
      arrow.textContent = "↗";
      button.append(number, content, arrow);
      button.addEventListener("click", () => {
        $("#search-dialog").close();
        if (!$("#route-view").hidden) backToField();
        selectSignal(item.id, true);
      });
      results.appendChild(button);
    });
  }

  function openSearch() {
    const dialog = $("#search-dialog");
    if (dialog.open) return;
    $("#signal-search").value = "";
    renderSearch();
    dialog.showModal();
    requestAnimationFrame(() => $("#signal-search").focus());
  }

  function updateParisTime() {
    try {
      const value = new Intl.DateTimeFormat("fr-FR", { timeZone: "Europe/Paris", hour: "2-digit", minute: "2-digit", hour12: false }).format(new Date());
      $("#paris-time").textContent = `PARIS ${value}`;
    } catch {
      $("#paris-time").textContent = "PARIS · CET";
    }
  }

  $("#signal-toggle").addEventListener("click", toggleCurrent);
  $("#route-build").addEventListener("click", buildRoute);
  $("#route-back").addEventListener("click", backToField);
  $("#route-copy").addEventListener("click", copyRoute);
  $("#route-download").addEventListener("click", downloadRoute);
  $("#search-open").addEventListener("click", openSearch);
  $("#signal-search").addEventListener("input", (event) => renderSearch(event.target.value));
  $("#search-dialog").addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      $("#search-dialog").close();
    }
  }, true);
  $("#field-reset").addEventListener("click", () => { resetCamera(); showToast("视野已复位"); });
  $("#quote-listen").addEventListener("click", toggleSpeech);
  $("#profile-open").addEventListener("click", openProfile);
  $("#profile-close").addEventListener("click", () => $("#profile-dialog").close());
  $$("[data-lens]").forEach((button) => button.addEventListener("click", () => setLens(button.dataset.lens)));

  $$("[data-slot]").forEach((slot, index) => {
    slot.addEventListener("click", () => {
      const id = selected[index];
      if (id) selectSignal(id, true);
      else showToast(`再连接 ${3 - selected.length} 个信号，即可生成路径`);
    });
  });

  document.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      openSearch();
      return;
    }
    if ($("#search-dialog").open || !$("#route-view").hidden || /INPUT|TEXTAREA/.test(document.activeElement?.tagName || "")) return;
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    const index = data.findIndex((item) => item.id === currentId);
    const next = (index + (event.key === "ArrowRight" ? 1 : -1) + data.length) % data.length;
    selectSignal(data[next].id);
  });

  window.addEventListener("resize", resize, { passive: true });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) cancelAnimationFrame(raf);
    else {
      lastFrame = performance.now();
      raf = requestAnimationFrame(drawFrame);
    }
  });
  reduceMotion.addEventListener?.("change", () => { velocity = { x: 0, y: 0 }; });

  resize();
  selectSignal(currentId);
  renderSearch();
  updateParisTime();
  setInterval(updateParisTime, 30000);
  raf = requestAnimationFrame(drawFrame);
})();

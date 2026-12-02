(function () {
  "use strict";
  const IMB = window.InteractiveMapBuilder;

  function enable(map, t) {
    const layers = IMB.parsePayload().layers;
    const all = L.latLngBounds();
    function layerBounds(layer) {
      const b = layer.bounds;
      return b?.length === 4 && b.every(Number.isFinite)
        ? L.latLngBounds([b[1], b[0]], [b[3], b[2]]) : L.latLngBounds();
    }
    for (const layer of layers) {
      const bounds = layerBounds(layer);
      if (bounds.isValid()) { all.extend(bounds); }
    }
    const extent = all.isValid() ? all : map.getBounds();
    const project = ([x, y]) => map.project([y, x], 0);
    const nw = map.project(extent.getNorthWest(), 0);
    const se = map.project(extent.getSouthEast(), 0);
    const middle = nw.add(se).divideBy(2);
    const size = se.subtract(nw);
    const outline = new Path2D();
    const candidates = layers.flatMap(layer => {
      const features = layer.feature_collection.features;
      if (features.length > 100) { return []; }
      const rings = features.flatMap(feature => {
        const shape = feature.geometry;
        if (shape?.type === "Polygon") { return shape.coordinates; }
        if (shape?.type === "MultiPolygon") { return shape.coordinates.flat(); }
        return [];
      });
      if (!rings.length || rings.reduce((total, ring) => total + ring.length, 0) > 5000) { return []; }
      const bounds = layerBounds(layer);
      if (!bounds.isValid()) { return []; }
      return [{ rings, area: (bounds.getEast() - bounds.getWest()) * (bounds.getNorth() - bounds.getSouth()) }];
    });
    candidates.sort((a, b) => b.area - a.area);
    for (const ring of candidates[0]?.rings || []) {
      ring.forEach((coordinate, index) => {
        const p = project(coordinate);
        if (index === 0) { outline.moveTo(p.x, p.y); }
        else { outline.lineTo(p.x, p.y); }
      });
      outline.closePath();
    }

    const shell = IMB.element("aside", undefined, "imb-overview-map");
    shell.id = "imb-overview-map";
    shell.setAttribute("aria-label", t.overview);
    const toggle = IMB.element("button", t.collapse, "imb-button");
    toggle.type = "button";
    toggle.setAttribute("aria-controls", "imb-overview-canvas");
    toggle.setAttribute("aria-expanded", "true");
    const heading = IMB.element("div", undefined, "imb-overview-heading");
    heading.append(IMB.element("strong", t.overview), toggle);
    const canvas = document.createElement("canvas");
    canvas.id = "imb-overview-canvas";
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", t.overview_extent);
    shell.append(heading, canvas);
    map.getContainer().parentElement.append(shell);

    let frame = 0;
    const context = canvas.getContext("2d");

    function render() {
      frame = 0;
      const w = canvas.clientWidth;
      const h = canvas.clientHeight;
      if (!w || !h) { return; }
      const ratio = devicePixelRatio || 1;
      if (canvas.width !== Math.round(w * ratio) || canvas.height !== Math.round(h * ratio)) {
        canvas.width = Math.round(w * ratio);
        canvas.height = Math.round(h * ratio);
      }
      const scale = Math.min((w - 24) / Math.max(size.x, .00001), (h - 24) / Math.max(size.y, .00001));
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      context.fillStyle = "#e8eee9";
      context.fillRect(0, 0, w, h);
      context.translate(w / 2, h / 2);
      context.scale(scale, scale);
      context.translate(-middle.x, -middle.y);
      context.fillStyle = "#d0e2da";
      context.strokeStyle = "#5c8275";
      context.lineWidth = 1 / scale;
      context.strokeRect(nw.x, nw.y, size.x, size.y);
      context.fill(outline, "evenodd");
      context.stroke(outline);

      const current = map.getBounds();
      const a = map.project(current.getNorthWest(), 0);
      const b = map.project(current.getSouthEast(), 0);
      const worldWidth = map.options.crs.scale(0);
      const wrap = Math.round(((a.x + b.x) / 2 - middle.x) / worldWidth) * worldWidth;
      const inset = 3 / scale;
      const clamp = (value, center, half) => Math.min(center + half - inset, Math.max(center - half + inset, value));
      const x = clamp(a.x - wrap, middle.x, w / (2 * scale));
      const y = clamp(a.y, middle.y, h / (2 * scale));
      const width = clamp(b.x - wrap, middle.x, w / (2 * scale)) - x;
      const height = clamp(b.y, middle.y, h / (2 * scale)) - y;
      context.fillStyle = "#17604b26";
      context.strokeStyle = "#194d3f";
      context.lineWidth = 2 / scale;
      context.fillRect(x, y, Math.max(width, 1 / scale), Math.max(height, 1 / scale));
      context.strokeRect(x, y, Math.max(width, 1 / scale), Math.max(height, 1 / scale));
    }

    function schedule() {
      if (!frame && !canvas.hidden) { frame = requestAnimationFrame(render); }
    }

    toggle.addEventListener("click", function () {
      canvas.hidden = !canvas.hidden;
      toggle.textContent = canvas.hidden ? t.expand : t.collapse;
      toggle.setAttribute("aria-expanded", String(!canvas.hidden));
      schedule();
    });
    map.on("move zoom resize", schedule);
    const observer = new ResizeObserver(schedule);
    observer.observe(shell);
    schedule();
    return function () {
      map.off("move zoom resize", schedule);
      observer.disconnect();
      if (frame) { cancelAnimationFrame(frame); }
      shell.remove();
    };
  }

  IMB.registerExtension({ name: "overview", description: "overview_description", enable });
}());

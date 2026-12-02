(function () {
  "use strict";

  const IMB = window.InteractiveMapBuilder;
  const FORMAT = "interactive-map-builder-review";
  const LIMIT = 5 * 1024 * 1024;
  const MAX_RECORDS = 5000;
  const MAX_VERTICES = 1000;
  const STATUSES = ["needs_change", "needs_verification", "approved"];
  const SHAPES = ["Point", "LineString", "Polygon"];
  const VERSION = /^[a-f0-9]{64}$/;

  function point(value) {
    return Array.isArray(value) && value.length === 2 && value.every(Number.isFinite) &&
      Math.abs(value[0]) <= 180 && Math.abs(value[1]) <= 90;
  }

  function geometry(value) {
    if (!value || !SHAPES.includes(value.type)) { return false; }
    if (value.type === "Point") { return point(value.coordinates); }
    const c = value.coordinates;
    if (!Array.isArray(c)) { return false; }
    const ring = value.type === "Polygon";
    const points = ring ? c[0] : c;
    if (ring && c.length !== 1) { return false; }
    if (!Array.isArray(points) || points.length > MAX_VERTICES + 1 || !points.every(point)) {
      return false;
    }
    if (!ring) { return points.length >= 2 && new Set(points.map(String)).size >= 2; }
    if (points.length < 4 || String(points[0]) !== String(points.at(-1))) { return false; }
    return points.slice(1).reduce(function (area, p, index) {
      const q = points[index];
      return area + (q[0] - points[0][0]) * (p[1] - points[0][1]) -
        (p[0] - points[0][0]) * (q[1] - points[0][1]);
    }, 0) !== 0;
  }

  function parseReview(value) {
    const bounded = (v, n) => typeof v === "string" && v.length <= n;
    const digest = v => typeof v === "string" && VERSION.test(v);
    const date = v => bounded(v, 40) && Number.isFinite(Date.parse(v));
    if (!value || value.format !== FORMAT || value.version !== 1 || value.crs !== "EPSG:4326" ||
        !digest(value.data_version) || !Array.isArray(value.records) || value.records.length > MAX_RECORDS) {
      throw new Error("invalid review envelope");
    }
    const ids = new Set();
    return value.records.map(function (item) {
      const target = item && item.target;
      if (!item || !bounded(item.id, 128) || !item.id || ids.has(item.id) ||
          !STATUSES.includes(item.status) || !bounded(item.note, 2000) ||
          !digest(item.data_version) || !date(item.created_at) || !date(item.updated_at) ||
          (item.geometry !== null && !geometry(item.geometry)) ||
          !target || !["object", "layer", "area"].includes(target.type) ||
          !bounded(target.label, 500) || !point(target.anchor)) {
        throw new Error("invalid review record");
      }
      if (target.type === "area" ? !item.geometry :
          (!bounded(target.layer_id, 256) || !target.layer_id || !digest(target.layer_version))) {
        throw new Error("invalid review target");
      }
      if (target.type === "object" && (!bounded(target.feature_id, 2048) || !target.feature_id ||
          typeof target.stable_id !== "boolean")) {
        throw new Error("invalid review object");
      }
      if (item.attachments !== undefined && (!Array.isArray(item.attachments) ||
          item.attachments.length > 20 || !item.attachments.every(ref => bounded(ref, 500)))) {
        throw new Error("invalid attachment references");
      }
      ids.add(item.id);
      const clean = { type: target.type, label: target.label, anchor: target.anchor };
      if (target.type !== "area") {
        Object.assign(clean, { layer_id: target.layer_id, layer_version: target.layer_version });
      }
      if (target.type === "object") {
        Object.assign(clean, { feature_id: target.feature_id, stable_id: target.stable_id });
      }
      return { id: item.id, target: clean, note: item.note, status: item.status,
        geometry: item.geometry && { type: item.geometry.type, coordinates: item.geometry.coordinates },
        data_version: item.data_version, created_at: item.created_at, updated_at: item.updated_at,
        attachments: item.attachments || [] };
    });
  }

  function enable(map, t, context, session) {
    const payload = IMB.parsePayload();
    const identity = JSON.parse(document.getElementById("imb-review-data").textContent);
    const layers = new Map(payload.layers.map(function (layer, index) {
      const id = IMB.layerId(layer, index);
      const info = identity.layers[id];
      return [id, { spec: layer.spec, label: IMB.layerTitle(layer, index), source: layer,
        version: info.version, preservesIds: info.preserves_source_ids,
        generated: new Set(info.generated_ids), byId: null }];
    }));
    const storageKey = FORMAT + "/" + identity.data_version;
    const app = document.getElementById("imb-app");
    const workspace = app.querySelector(".imb-workspace");
    const overlays = L.layerGroup().addTo(map);
    const preview = L.layerGroup().addTo(map);
    const focus = L.layerGroup().addTo(map);
    const markStyle = { color: "#8e483a", weight: 3, dashArray: "5 4", fillOpacity: .14, interactive: false };
    const registrations = [];
    let drawing = null;
    let active = true;

    function envelope() {
      return { format: FORMAT, version: 1, crs: "EPSG:4326", map_title: payload.spec.title,
        data_version: identity.data_version, records: session.records };
    }

    if (!session.records) {
      session.records = [];
      session.dirty = false;
      session.cache = true;
      try {
        const raw = window.localStorage.getItem(storageKey);
        if (raw) {
          const saved = JSON.parse(raw);
          if (saved.bundle.data_version !== identity.data_version) { throw new Error("stale review"); }
          session.records = parseReview(saved.bundle);
          session.dirty = saved.dirty === true;
        }
      } catch (_) { session.cache = false; }
    }

    function persist() {
      try {
        window.localStorage.setItem(storageKey, JSON.stringify({ bundle: envelope(), dirty: session.dirty }));
        session.cache = true;
      } catch (_) { session.cache = false; }
    }

    function button(id, label, fn) {
      const node = IMB.element("button", label, "imb-button");
      node.id = "imb-review-" + id;
      node.type = "button";
      node.addEventListener("click", fn);
      return node;
    }

    function choose(id, entries) {
      const select = document.createElement("select");
      select.id = "imb-review-" + id;
      entries.forEach(function ([value, label]) {
        const option = IMB.element("option", label);
        option.value = value;
        select.append(option);
      });
      return select;
    }

    function field(label, node) {
      const wrapper = document.createElement("label");
      wrapper.append(IMB.element("span", label, "imb-review-label"), node);
      return wrapper;
    }

    function row(...nodes) {
      const node = IMB.element("div", undefined, "imb-review-row");
      node.append(...nodes);
      return node;
    }

    function coordinate(latlng) {
      const wrapped = latlng.wrap();
      return [Number(wrapped.lng.toFixed(6)), Number(wrapped.lat.toFixed(6))];
    }

    function featureFor(layer, id) {
      if (!layer.byId) {
        layer.byId = new Map(layer.source.feature_collection.features.map(feature =>
          [IMB.featureId(feature, layer.spec, ""), feature]));
      }
      return layer.byId.get(id);
    }

    function scopeTarget(id, feature) {
      const layer = layers.get(id);
      if (!layer) { return null; }
      if (!feature) {
        const b = layer.source.bounds;
        const center = Array.isArray(b) && b.length === 4 && b.every(Number.isFinite)
          ? L.latLng((b[1] + b[3]) / 2, (b[0] + b[2]) / 2) : map.getCenter();
        return { type: "layer", label: layer.label.slice(0, 500), anchor: coordinate(center),
          layer_id: id, layer_version: layer.version };
      }
      const featureId = IMB.featureId(feature, layer.spec, "");
      if (!featureId) { return null; }
      const bounds = L.geoJSON(feature).getBounds();
      return { type: "object", label: IMB.text(feature.properties?.__label || featureId).slice(0, 500),
        anchor: coordinate(bounds.isValid() ? bounds.getCenter() : map.getCenter()), layer_id: id,
        layer_version: layer.version, feature_id: featureId,
        stable_id: layer.preservesIds && !layer.generated.has(featureId) };
    }

    function match(item) {
      const target = item.target;
      if (target.type === "area") { return item.data_version === identity.data_version ? "matched" : "recheck"; }
      const layer = layers.get(target.layer_id);
      if (!layer) { return "unmatched"; }
      if (target.type === "layer") { return layer.version === target.layer_version ? "matched" : "recheck"; }
      if (!featureFor(layer, target.feature_id)) { return "unmatched"; }
      if (layer.version === target.layer_version) { return "matched"; }
      return target.stable_id && layer.preservesIds && !layer.generated.has(target.feature_id) ? "recheck" : "unmatched";
    }

    const panel = IMB.element("aside", undefined, "imb-review-panel");
    panel.id = "imb-review-panel";
    panel.setAttribute("aria-label", t.review);
    const heading = IMB.element("div", undefined, "imb-review-top");
    const title = IMB.element("h2", t.review);
    const body = IMB.element("div", undefined, "imb-review-body");
    body.id = "imb-review-body";
    const collapse = button("collapse", t.collapse, function () {
      if (!body.hidden && drawing) { stopDrawing(); }
      body.hidden = !body.hidden;
      panel.classList.toggle("is-collapsed", body.hidden);
      collapse.textContent = body.hidden ? t.expand : t.collapse;
      collapse.setAttribute("aria-expanded", String(!body.hidden));
    });
    collapse.setAttribute("aria-controls", body.id);
    collapse.setAttribute("aria-expanded", "true");
    heading.append(title, collapse);
    panel.append(heading, body);

    const notice = IMB.element("p", "", "imb-review-message");
    notice.setAttribute("role", "status");
    const saveState = IMB.element("p", "", "imb-review-export-state");
    saveState.setAttribute("aria-live", "polite");
    const cacheHint = IMB.element("p", t.cache_unavailable, "imb-review-hint");
    const layerEntries = Array.from(layers, ([id, layer]) => [id, layer.label]);
    const layerSelect = choose("layer", layerEntries);
    if (layers.has(context.layer())) { layerSelect.value = context.layer(); }
    const aboutLayer = button("new-layer", t.add_layer, function () {
      newDraft(scopeTarget(layerSelect.value));
    });
    const aboutObject = button("new-object", t.add_object, function () {
      const selected = context.selection();
      if (selected) { newDraft(scopeTarget(selected.id, selected.feature)); }
      else { message(t.select_object); }
    });
    const aboutArea = button("new-area", t.add_area, function () {
      newDraft({ type: "area", label: t.area, anchor: coordinate(map.getCenter()) });
    });

    const importInput = document.createElement("input");
    importInput.type = "file";
    importInput.accept = ".json,application/json";
    importInput.hidden = true;
    const exportButton = button("export", t.export, exportReviews);
    const importButton = button("import", t.import, () => importInput.click());
    importInput.addEventListener("change", async function () {
      const file = importInput.files[0];
      importInput.value = "";
      if (!file) { return; }
      try {
        if (file.size > LIMIT) { throw new Error("large review file"); }
        const bundle = JSON.parse(await file.text());
        if (!active) { return; }
        const incoming = parseReview(bundle);
        if (bundle.data_version !== identity.data_version && !window.confirm(t.confirm_version)) {
          message(t.import_cancelled);
          return;
        }
        let added = 0;
        let conflicts = 0;
        const known = new Map(session.records.map(item => [item.id, item]));
        incoming.forEach(function (item) {
          const old = known.get(item.id);
          if (!old) { known.set(item.id, item); added += 1; }
          else if (JSON.stringify(old) !== JSON.stringify(item)) { conflicts += 1; }
        });
        if (known.size > MAX_RECORDS) { throw new Error("too many review records"); }
        session.records = Array.from(known.values());
        session.dirty = session.dirty || added > 0;
        persist();
        renderList();
        message(t.import_result.replace("{added}", added).replace("{conflicts}", conflicts));
      } catch (_) { if (active) { message(t.invalid_import); } }
    });

    const editor = IMB.element("section", undefined, "imb-review-editor");
    const targetText = IMB.element("p", "", "imb-review-target");
    const draftNotice = IMB.element("p", "", "imb-review-hint");
    const status = choose("status", [["", t.choose_status]].concat(STATUSES.map(s => [s, t[s]])));
    const note = document.createElement("textarea");
    note.id = "imb-review-note";
    note.maxLength = 2000;
    note.rows = 3;
    note.addEventListener("input", () => { session.draft.note = note.value; markDraft(); });
    status.addEventListener("change", () => { session.draft.status = status.value; markDraft(); });
    const drawButtons = SHAPES.map(shape => button("draw-" + shape.toLowerCase(), t[shape], () => startDrawing(shape)));
    const undo = button("undo", t.undo, function () {
      if (drawing) { drawing.points.pop(); updateDrawing(); }
    });
    const finish = button("finish", t.finish, finishDrawing);
    const cancelDraw = button("cancel-drawing", t.cancel_drawing, stopDrawing);
    const clearMark = button("clear-mark", t.clear_mark, function () {
      stopDrawing();
      session.draft.geometry = null;
      markDraft();
      syncEditor();
    });
    const drawingActions = row(undo, finish, cancelDraw);
    const save = button("save", t.save, saveReview);
    save.classList.add("imb-review-save");
    const cancel = button("cancel", t.cancel, function () {
      if (!canLeaveDraft()) { return; }
      stopDrawing();
      session.draft = null;
      syncEditor();
      message("");
    });
    editor.append(targetText, draftNotice, field(t.status, status), field(t.note, note),
      row(...drawButtons, clearMark), drawingActions, row(save, cancel));

    const statusFilter = choose("filter-status", [["", t.all_statuses]].concat(STATUSES.map(s => [s, t[s]])));
    const layerFilter = choose("filter-layer", [["", t.all_layers], ["@area", t.area]].concat(layerEntries));
    statusFilter.addEventListener("change", renderList);
    layerFilter.addEventListener("change", renderList);
    const filters = IMB.element("div", undefined, "imb-review-filters");
    filters.append(field(t.filter_status, statusFilter), field(t.filter_layer, layerFilter));
    const list = IMB.element("ul", undefined, "imb-review-list");
    list.id = "imb-review-list";
    const listHeading = IMB.element("h3", t.list, "imb-review-list-heading");
    const layerLabel = field(t.layer, layerSelect);
    body.append(row(aboutObject, aboutArea), layerLabel, row(aboutLayer), editor,
      row(exportButton, importButton, importInput), saveState, cacheHint, notice, listHeading, filters, list);

    function message(text) {
      notice.textContent = text;
    }

    function markDraft() {
      session.draft.changed = true;
      updateSaveState();
    }

    function updateSaveState() {
      const dirty = session.dirty || Boolean(session.draft?.changed);
      saveState.textContent = dirty ? t.pending_export : session.records.length ? t.exported : "";
      saveState.dataset.dirty = String(dirty);
      cacheHint.hidden = session.cache;
      exportButton.disabled = session.records.length === 0 && !session.dirty;
    }

    function canLeaveDraft() {
      return !session.draft?.changed || window.confirm(t.discard_draft);
    }

    function newDraft(target) {
      if (!target || !canLeaveDraft()) { return; }
      stopDrawing();
      session.draft = { target, note: "", status: "", geometry: null, changed: false };
      syncEditor();
      message("");
      if (!body.hidden) { editor.scrollIntoView({ block: "nearest" }); }
    }

    function edit(item) {
      if (!canLeaveDraft()) { return; }
      stopDrawing();
      session.draft = { target: item.target, note: item.note, status: match(item) === "recheck" ? "" : item.status,
        geometry: item.geometry, original: item, changed: false };
      syncEditor();
      editor.scrollIntoView({ block: "nearest" });
      note.focus({ preventScroll: true });
    }

    function syncEditor() {
      const draft = session.draft;
      editor.hidden = !draft;
      preview.clearLayers();
      drawButtons.forEach(button => button.setAttribute("aria-pressed", "false"));
      drawingActions.hidden = !drawing;
      if (draft) {
        const state = draft.original ? match(draft.original) : "matched";
        targetText.textContent = t[draft.target.type] + " · " + draft.target.label;
        note.value = draft.note;
        status.value = draft.status;
        save.textContent = state === "recheck" ? t.confirm_target : t.save;
        draftNotice.textContent = state === "matched" ? "" : t[state];
        clearMark.hidden = !draft.geometry;
        if (draft.geometry) { draw(preview, draft.geometry); }
      }
      updateSaveState();
    }

    function draw(group, shape) {
      return L.geoJSON(shape, {
        style: markStyle,
        interactive: false,
        pointToLayer: (_, latlng) => L.circleMarker(latlng, { ...markStyle, radius: 7, fillOpacity: .55 })
      }).addTo(group);
    }

    function startDrawing(shape) {
      stopDrawing();
      const shield = IMB.element("button", undefined, "imb-review-drawing");
      shield.type = "button";
      shield.setAttribute("aria-label", t.draw_on_map);
      drawing = { shape, points: [], shield, dragging: map.dragging.enabled() };
      if (drawing.dragging) { map.dragging.disable(); }
      shield.addEventListener("click", function (event) {
        event.stopPropagation();
        if (drawing.points.length >= MAX_VERTICES) { return; }
        const p = coordinate(event.detail === 0 ? map.getCenter() : map.mouseEventToLatLng(event));
        if (shape === "Point") { drawing.points = [p]; }
        else { drawing.points.push(p); }
        updateDrawing();
      });
      shield.addEventListener("keydown", function (event) {
        if (event.key === "Escape") { stopDrawing(); }
      });
      map.getContainer().append(shield);
      drawingActions.hidden = false;
      drawButtons[SHAPES.indexOf(shape)].setAttribute("aria-pressed", "true");
      shield.focus({ preventScroll: true });
      updateDrawing();
    }

    function currentShape() {
      if (!drawing || !drawing.points.length) { return null; }
      const { shape, points } = drawing;
      if (shape === "Point") { return { type: shape, coordinates: points[0] }; }
      return { type: shape, coordinates: shape === "Polygon" ? [[...points, points[0]]] : points.slice() };
    }

    function updateDrawing() {
      preview.clearLayers();
      const shape = currentShape();
      if (geometry(shape)) { draw(preview, shape); }
      else if (drawing.points.length === 1) { draw(preview, { type: "Point", coordinates: drawing.points[0] }); }
      else if (drawing.points.length > 1) { draw(preview, { type: "LineString", coordinates: drawing.points }); }
      finish.disabled = !geometry(shape);
      undo.disabled = drawing.points.length === 0;
      message(t.draw_hint.replace("{count}", drawing.points.length));
    }

    function finishDrawing() {
      const shape = currentShape();
      if (!geometry(shape)) { return; }
      session.draft.geometry = shape;
      if (session.draft.target.type === "area") {
        session.draft.target = { ...session.draft.target, anchor: coordinate(L.geoJSON(shape).getBounds().getCenter()) };
      }
      markDraft();
      stopDrawing();
      save.focus({ preventScroll: true });
    }

    function stopDrawing() {
      if (!drawing) { return; }
      const focused = document.activeElement === drawing.shield;
      const index = SHAPES.indexOf(drawing.shape);
      drawing.shield.remove();
      if (drawing.dragging) { map.dragging.enable(); }
      drawing = null;
      syncEditor();
      message("");
      if (focused) { drawButtons[index].focus({ preventScroll: true }); }
    }

    function saveReview() {
      const draft = session.draft;
      if (!draft || drawing || !STATUSES.includes(draft.status) || (draft.target.type === "area" && !draft.geometry)) {
        message(t.complete_draft);
        return;
      }
      const old = draft.original;
      if (!old && session.records.length >= MAX_RECORDS) { message(t.limit); return; }
      const state = old ? match(old) : "matched";
      let target = draft.target;
      let dataVersion = old?.data_version || identity.data_version;
      if (state === "recheck") {
        if (target.type !== "area") {
          const feature = target.type === "object" ? featureFor(layers.get(target.layer_id), target.feature_id) : null;
          target = scopeTarget(target.layer_id, feature);
        }
        dataVersion = identity.data_version;
      }
      const now = new Date().toISOString();
      const id = old?.id || Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join("");
      const item = { id, target, note: draft.note.trim(), status: draft.status, geometry: draft.geometry,
        data_version: dataVersion, created_at: old?.created_at || now, updated_at: now,
        attachments: old?.attachments || [] };
      const index = session.records.findIndex(existing => existing.id === id);
      if (index < 0) { session.records.push(item); }
      else { session.records[index] = item; }
      session.draft = null;
      session.dirty = true;
      persist();
      syncEditor();
      renderList();
      message(t.saved);
    }

    function locate(item, state, candidate = false) {
      focus.clearLayers();
      const target = item.target;
      const layer = layers.get(target.layer_id);
      let bounds;
      if (item.geometry && !candidate) { bounds = L.geoJSON(item.geometry).getBounds(); }
      else if ((state === "matched" || candidate) && target.type === "object") {
        bounds = draw(focus, featureFor(layer, target.feature_id)).getBounds();
      } else if ((state === "matched" || candidate) && target.type === "layer") {
        const b = layer.source.bounds;
        if (Array.isArray(b) && b.length === 4 && b.every(Number.isFinite)) {
          bounds = L.latLngBounds([b[1], b[0]], [b[3], b[2]]);
        }
      }
      if (bounds?.isValid()) { map.fitBounds(bounds, { maxZoom: 18, padding: [34, 34], animate: false }); }
      else { map.panTo([target.anchor[1], target.anchor[0]], { animate: false }); }
    }

    function renderList() {
      overlays.clearLayers();
      list.replaceChildren();
      session.records.forEach(function (item) {
        if (item.geometry) { draw(overlays, item.geometry); }
        const state = match(item);
        const effective = state === "matched" ? item.status : "needs_verification";
        const layerId = item.target.layer_id || "@area";
        if ((statusFilter.value && statusFilter.value !== effective) ||
            (layerFilter.value && layerFilter.value !== layerId)) { return; }
        const li = IMB.element("li", undefined, "imb-review-item");
        li.dataset.reviewId = item.id;
        li.dataset.match = state;
        li.dataset.status = effective;
        const title = IMB.element("strong", item.target.label);
        const layerName = layers.get(item.target.layer_id)?.label;
        li.append(title, IMB.element("span", [t[item.target.type], layerName, t[effective]].filter(Boolean).join(" · "),
          "imb-review-hint"));
        if (state !== "matched") {
          li.append(IMB.element("p", t[state] + " " + t.previous.replace("{status}", t[item.status]), "imb-review-hint"));
        }
        if (item.note) { li.append(IMB.element("p", item.note)); }
        const location = button("locate-" + item.id, t.locate, () => locate(item, state));
        const update = button("edit-" + item.id, t.edit, () => edit(item));
        const remove = button("delete-" + item.id, t.remove, function () {
          if (!window.confirm(t.confirm_delete)) { return; }
          if (session.draft?.original?.id === item.id) {
            stopDrawing();
            session.draft = null;
            syncEditor();
          }
          session.records = session.records.filter(existing => existing.id !== item.id);
          session.dirty = true;
          focus.clearLayers();
          persist();
          renderList();
        });
        li.append(row(location, update, remove));
        if (state === "recheck" && item.target.type !== "area") {
          li.append(row(button("candidate-" + item.id, t.locate_candidate, () => locate(item, state, true))));
        }
        list.append(li);
      });
      if (!list.children.length) {
        list.append(IMB.element("li", session.records.length ? t.no_matches : t.empty, "imb-review-empty"));
      }
      updateSaveState();
    }

    function exportReviews() {
      if (session.draft?.changed || drawing) { message(t.save_first); return; }
      const data = new Blob([JSON.stringify(envelope(), null, 2) + "\n"], { type: "application/json" });
      if (data.size > LIMIT) { message(t.limit); return; }
      const url = URL.createObjectURL(data);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = "review.json";
      document.body.append(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      session.dirty = false;
      persist();
      updateSaveState();
      message(t.export_done);
    }

    context.groups.forEach(function ({ id, group }) {
      const handler = function (event) {
        if (drawing || session.draft?.changed || session.draft?.original) { return; }
        const feature = event.layer?.feature || event.propagatedFrom?.feature;
        if (!feature) { return; }
        layerSelect.value = id;
        newDraft(scopeTarget(id, feature));
      };
      group.on("click", handler);
      registrations.push(() => group.off("click", handler));
    });

    workspace.append(panel);
    app.classList.add("is-review-open");
    const observer = new ResizeObserver(() => map.invalidateSize({ pan: false }));
    observer.observe(map.getContainer());
    syncEditor();
    renderList();
    collapse.focus({ preventScroll: true });
    return function () {
      active = false;
      stopDrawing();
      registrations.forEach(remove => remove());
      observer.disconnect();
      map.removeLayer(overlays);
      map.removeLayer(preview);
      map.removeLayer(focus);
      panel.remove();
      app.classList.remove("is-review-open");
      requestAnimationFrame(() => map.invalidateSize({ pan: false }));
    };
  }

  IMB.registerExtension({ name: "review", description: "description", enable });
}());

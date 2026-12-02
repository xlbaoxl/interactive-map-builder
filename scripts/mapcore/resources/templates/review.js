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

  const bounded = (value, max) => typeof value === "string" && value.length <= max;
  const digest = value => typeof value === "string" && VERSION.test(value);
  const date = value => bounded(value, 40) && Number.isFinite(Date.parse(value));

  function reference(target, allowArea = false) {
    if (!target || !bounded(target.label, 500) || !point(target.anchor) ||
        !(target.type === "object" || target.type === "layer" || (allowArea && target.type === "area"))) {
      throw new Error("invalid review target");
    }
    const clean = { type: target.type, label: target.label, anchor: target.anchor };
    if (target.type === "area") { return clean; }
    if (!target.layer_id || !bounded(target.layer_id, 256) || !digest(target.layer_version)) {
      throw new Error("invalid review layer");
    }
    Object.assign(clean, { layer_id: target.layer_id, layer_version: target.layer_version });
    if (target.type === "object") {
      if (!target.feature_id || !bounded(target.feature_id, 2048) || typeof target.stable_id !== "boolean") {
        throw new Error("invalid review object");
      }
      Object.assign(clean, { feature_id: target.feature_id, stable_id: target.stable_id });
    }
    return clean;
  }

  function validSnapshot(view) {
    const camera = view?.state?.map;
    return Array.isArray(camera?.center) && camera.center.length === 2 &&
      point([camera.center[1], camera.center[0]]) && Number.isFinite(camera.zoom) &&
      camera.zoom >= 0 && camera.zoom <= 30 && Array.isArray(view.bounds) &&
      view.bounds.length === 4 && view.bounds.every(Number.isFinite);
  }

  function attachment(item) {
    const extension = IMB.opinionAudioExtension(item?.mime);
    if (!item || item.kind !== "audio" || !extension || !/^[a-f0-9]{32}$/.test(item.id) ||
        item.filename !== item.id + "." + extension || !Number.isSafeInteger(item.bytes) ||
        item.bytes <= 0 || item.bytes > 256 * 1024 * 1024 ||
        !(item.duration === null || Number.isFinite(item.duration) && item.duration >= 0) ||
        !Array.isArray(item.timeline) || item.timeline.length > 4000 ||
        !item.timeline.every((step, index) => Number.isFinite(step?.seconds) && step.seconds >= 0 &&
          (!index || step.seconds >= item.timeline[index - 1].seconds) && validSnapshot(step.view))) {
      throw new Error("invalid audio attachment");
    }
    return { id: item.id, kind: "audio", mime: item.mime, bytes: item.bytes, filename: item.filename,
      duration: item.duration, timeline: item.timeline.map(step => ({ seconds: step.seconds, view: step.view })) };
  }

  function legacy(item, fromV1) {
    if (!item) { return null; }
    if (!STATUSES.includes(item.status) || (item.attachments !== undefined &&
        (!Array.isArray(item.attachments) || item.attachments.length > 20 ||
          !item.attachments.every(ref => bounded(ref, 500))))) {
      throw new Error("invalid legacy review");
    }
    const target = reference(item.target, true);
    if (fromV1 && target.type === "area" && !item.geometry) { throw new Error("missing area"); }
    return { target, status: item.status, attachments: item.attachments || [] };
  }

  function parseReview(value) {
    if (!value || value.format !== FORMAT || ![1, 2].includes(value.version) || value.crs !== "EPSG:4326" ||
        !digest(value.data_version) || !Array.isArray(value.records) || value.records.length > MAX_RECORDS) {
      throw new Error("invalid review envelope");
    }
    const ids = new Set();
    const fromV1 = value.version === 1;
    return value.records.map(function (item) {
      if (!item || !bounded(item.id, 128) || !item.id || ids.has(item.id) || !bounded(item.note, 12000) ||
          !digest(item.data_version) || !date(item.created_at) || !date(item.updated_at)) {
        throw new Error("invalid review record");
      }
      ids.add(item.id);
      const old = legacy(fromV1 ? item : item.legacy, fromV1);
      const references = fromV1 ? (old.target.type === "area" ? [] : [old.target]) : item.references;
      const annotations = fromV1 ? (item.geometry === null ? [] : [item.geometry]) : item.annotations;
      const view = fromV1 ? null : item.view;
      const attachments = fromV1 ? [] : item.attachments;
      if (!Array.isArray(references) || references.length > 100 ||
          !Array.isArray(annotations) || annotations.length > 60 || !annotations.every(geometry) ||
          !(view === null || validSnapshot(view)) || !Array.isArray(attachments) || attachments.length > 20) {
        throw new Error("invalid review context");
      }
      return { id: item.id, note: item.note, references: references.map(target => reference(target)),
        annotations: annotations.map(shape => ({ type: shape.type, coordinates: shape.coordinates })),
        view, attachments: attachments.map(attachment), legacy: old,
        data_version: item.data_version, created_at: item.created_at, updated_at: item.updated_at };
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
    const paneName = "imb-opinion-marks";
    const markPane = map.getPane(paneName) || map.createPane(paneName);
    markPane.style.zIndex = "565";
    markPane.style.pointerEvents = "none";
    const markRenderer = L.canvas({ pane: paneName });
    const savedMarks = L.layerGroup().addTo(map);
    const preview = L.layerGroup().addTo(map);
    const focus = L.layerGroup().addTo(map);
    const urls = new Set();
    const store = IMB.opinionAudioStore(session);
    let drawing = null;
    let active = true;
    let linking = false;
    let transferring = false;
    let soundEpoch = 0;
    const volatileAudio = session.volatileAudio ||= new Set();

    function envelope() {
      return { format: FORMAT, version: 2, crs: "EPSG:4326", map_title: payload.spec.title,
        data_version: identity.data_version, records: session.records };
    }

    function draft() {
      return { note: "", references: [], annotations: [], attachments: [], changed: false };
    }

    if (!session.records) {
      session.records = [];
      session.dirty = false;
      session.cache = true;
      session.draft = draft();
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
        const data = JSON.stringify({ bundle: envelope(), dirty: session.dirty });
        if (new Blob([data]).size > LIMIT) { throw new Error("cache size"); }
        window.localStorage.setItem(storageKey, data);
        session.cache = true;
      } catch (_) { session.cache = false; }
      updateState();
    }

    function button(id, label, fn) {
      const node = IMB.element("button", label, "imb-button");
      if (id) { node.id = "imb-review-" + id; }
      node.type = "button";
      node.addEventListener("click", fn);
      return node;
    }

    function row(...nodes) {
      const node = IMB.element("div", undefined, "imb-review-row");
      node.append(...nodes);
      return node;
    }

    function featureFor(layer, id) {
      if (!layer.byId) {
        layer.byId = new Map(layer.source.feature_collection.features.map(feature =>
          [IMB.featureId(feature, layer.spec, ""), feature]));
      }
      return layer.byId.get(id);
    }

    function coordinate(latlng) {
      const wrapped = latlng.wrap();
      return [Number(wrapped.lng.toFixed(6)), Number(wrapped.lat.toFixed(6))];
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
      if (!featureId || featureId.length > 2048) { return null; }
      const bounds = L.geoJSON(feature).getBounds();
      return { type: "object", label: IMB.text(feature.properties?.__label || featureId).slice(0, 500),
        anchor: coordinate(bounds.isValid() ? bounds.getCenter() : map.getCenter()), layer_id: id,
        layer_version: layer.version, feature_id: featureId,
        stable_id: layer.preservesIds && !layer.generated.has(featureId) };
    }

    function match(target) {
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
    heading.append(IMB.element("h2", t.review), collapse);
    panel.append(heading, body);

    const notice = IMB.element("p", "", "imb-review-message");
    notice.setAttribute("role", "status");
    const saveState = IMB.element("p", "", "imb-review-export-state");
    saveState.setAttribute("aria-live", "polite");
    const cacheHint = IMB.element("p", t.cache_unavailable, "imb-review-hint");
    const note = document.createElement("textarea");
    note.id = "imb-review-note";
    note.maxLength = 12000;
    note.rows = 3;
    note.placeholder = t.placeholder;
    note.setAttribute("aria-label", t.note);
    note.addEventListener("input", () => { session.draft.note = note.value; touch(); });

    const audioDraft = IMB.element("div", undefined, "imb-review-audio-draft");
    const record = button("record", t.record, () => {
      if (transferring) { return; }
      if (recorder.recording()) { recorder.stop(); }
      else if (session.draft.attachments.length < 20) { recorder.start(); }
      else { message(t.limit); }
    });
    const audioTime = IMB.element("span", "", "imb-review-recording");
    audioTime.hidden = true;
    const mark = button("mark-view", t.mark_view, () => {
      recorder.mark();
      message(t.view_marked);
    });
    mark.hidden = true;
    const recorder = IMB.opinionRecorder(map, store, {
      state(state, duration) {
        audioTime.hidden = state === "idle";
        audioTime.textContent = state === "recording" ? t.recording.replace("{time}", clock(duration)) : t[state];
        record.textContent = state === "recording" ? t.stop_record : t.record;
        record.disabled = state === "permission" || state === "finishing";
        mark.hidden = state !== "recording";
        updateState();
      },
      error(key) { message(t[key]); },
      complete(item, temporary) {
        if (temporary) { volatileAudio.add(item.id); }
        session.draft.attachments.push(item);
        touch();
        updateEditor();
      }
    });

    const audioInput = document.createElement("input");
    audioInput.type = "file";
    audioInput.accept = "audio/*,.webm,.m4a,.ogg,.wav,.mp3,.flac";
    audioInput.hidden = true;
    audioInput.addEventListener("change", async function () {
      const file = audioInput.files[0];
      audioInput.value = "";
      if (!file || recorder.busy() || session.draft.attachments.length >= 20) { return; }
      const extension = IMB.opinionAudioExtension(file.type);
      if (!extension || !file.size || file.size > 256 * 1024 * 1024) { message(t.audio_unavailable); return; }
      const item = { id: IMB.opinionId(), kind: "audio", mime: file.type, bytes: file.size,
        duration: null, timeline: [] };
      item.filename = item.id + "." + extension;
      transferring = true;
      updateState();
      if (!await store.put(item.id, 0, file)) {
        volatileAudio.add(item.id);
        message(t.audio_storage);
      }
      transferring = false;
      session.draft.attachments.push(item);
      touch();
      updateEditor();
    });

    const links = IMB.element("div", undefined, "imb-review-links");
    const controls = IMB.element("div");
    controls.id = "imb-review-link-controls";
    controls.hidden = true;
    const layerSelect = document.createElement("select");
    layerSelect.id = "imb-review-layer";
    layerSelect.setAttribute("aria-label", t.layer);
    for (const [id, layer] of layers) {
      const option = IMB.element("option", layer.label);
      option.value = id;
      layerSelect.append(option);
    }
    const addSelected = button("add-selected", t.add_object, () => addReference(context.selection()));
    controls.append(IMB.element("p", t.link_hint, "imb-review-hint"), row(addSelected),
      row(layerSelect, button("add-layer", t.add_layer, () => addReference({ id: layerSelect.value }))));
    const linkToggle = button("link", t.link, function () {
      linking = !linking;
      controls.hidden = !linking;
      linkToggle.setAttribute("aria-expanded", String(linking));
      if (linking && layers.has(context.layer())) { layerSelect.value = context.layer(); }
    });
    linkToggle.setAttribute("aria-controls", controls.id);
    linkToggle.setAttribute("aria-expanded", "false");
    const unsubscribe = IMB.link_by_id.on("select", event => {
      if (linking && !drawing && ["map", "dom", "keyboard"].includes(event.source)) {
        addReference(context.selection());
      }
    });

    const drawBox = IMB.element("div", undefined, "imb-review-marks");
    drawBox.id = "imb-review-draw-tools";
    drawBox.hidden = true;
    const drawToggle = button("draw", t.draw, function () {
      if (!drawBox.hidden) { stopDrawing(); }
      drawBox.hidden = !drawBox.hidden;
      drawToggle.setAttribute("aria-expanded", String(!drawBox.hidden));
    });
    drawToggle.setAttribute("aria-controls", drawBox.id);
    drawToggle.setAttribute("aria-expanded", "false");
    const drawButtons = SHAPES.map(shape => button("draw-" + shape.toLowerCase(), t[shape], () => startDrawing(shape)));
    const undo = button("undo", t.undo, () => { drawing.points.pop(); updateDrawing(); });
    const finish = button("finish", t.finish, finishDrawing);
    const drawActions = row(undo, finish, button("cancel-drawing", t.cancel_drawing, stopDrawing));
    drawActions.hidden = true;
    const marks = IMB.element("div", undefined, "imb-review-links");
    drawBox.append(row(...drawButtons), drawActions, marks);

    const save = button("save", t.save, saveReview);
    save.classList.add("imb-review-save");
    const cancel = button("cancel", t.cancel, () => {
      if (!canLeave()) { return; }
      discardNewAudio();
      session.draft = draft();
      stopDrawing();
      updateEditor();
      message("");
    });
    const editorHeading = IMB.element("h3", t.record_opinion);
    const editor = IMB.element("section", undefined, "imb-review-editor");
    editor.append(editorHeading, note, row(record, linkToggle, drawToggle, save, cancel), audioTime, mark,
      controls, links, drawBox, audioDraft, IMB.element("p", t.auto_view, "imb-review-hint"));

    const list = IMB.element("ul", undefined, "imb-review-list");
    list.id = "imb-review-list";
    const search = document.createElement("input");
    search.type = "search";
    search.placeholder = t.search_reviews;
    search.setAttribute("aria-label", t.search_reviews);
    search.addEventListener("input", renderList);
    const handoff = document.createElement("details");
    handoff.className = "imb-review-handoff";
    const importInput = document.createElement("input");
    importInput.type = "file";
    importInput.accept = ".json,.zip,application/json,application/zip";
    importInput.hidden = true;
    const exportButton = button("export", t.export, exportReviews);
    importInput.addEventListener("change", async () => {
      const file = importInput.files[0];
      importInput.value = "";
      if (!file || transferring) { return; }
      transferring = true;
      updateState();
      try {
        const files = file.name.toLowerCase().endsWith(".zip") ? await IMB.opinionUnpack(file) : null;
        const json = files ? files.get("review.json") : file;
        if (json.size > LIMIT) { throw new Error("large review file"); }
        const bundle = JSON.parse(await json.text());
        const incoming = parseReview(bundle);
        if (bundle.data_version !== identity.data_version && !window.confirm(t.confirm_version)) {
          message(t.import_cancelled);
          return;
        }
        let added = 0;
        let conflicts = 0;
        const known = new Map(session.records.map(item => [item.id, item]));
        for (const item of incoming) {
          const old = known.get(item.id);
          if (!old) { known.set(item.id, item); added++; }
          else if (JSON.stringify(old) !== JSON.stringify(item)) { conflicts++; }
        }
        if (known.size > MAX_RECORDS) { throw new Error("too many review records"); }
        const imported = incoming.filter(item => known.get(item.id) === item ||
          JSON.stringify(known.get(item.id)) === JSON.stringify(item));
        for (const item of imported) {
          for (const audio of item.attachments) {
            const blob = files?.get("audio/" + audio.filename);
            if (blob && blob.size !== audio.bytes) { throw new Error("incorrect audio size"); }
          }
        }
        let missing = 0;
        for (const item of imported) {
          for (const audio of item.attachments) {
            if (await store.read(audio)) { continue; }
            const blob = files?.get("audio/" + audio.filename);
            if (blob?.size !== audio.bytes) { missing++; continue; }
            await store.remove(audio.id);
            if (!await store.put(audio.id, 0, blob.slice(0, blob.size, audio.mime))) { volatileAudio.add(audio.id); }
          }
        }
        session.records = Array.from(known.values());
        session.dirty = session.dirty || added > 0;
        persist();
        renderList();
        message(t.import_result.replace("{added}", added).replace("{conflicts}", conflicts) +
          (missing ? " " + t.audio_missing : ""));
      } catch (_) { message(t.invalid_import); }
      finally { transferring = false; updateState(); }
    });
    handoff.append(IMB.element("summary", t.handoff), row(exportButton,
      button("import", t.import, () => importInput.click()), button("import-audio", t.import_audio, () => audioInput.click())),
      importInput, audioInput, IMB.element("p", t.handoff_hint, "imb-review-hint"));
    body.append(editor, notice, saveState, cacheHint, IMB.element("h3", t.list, "imb-review-list-heading"),
      search, list, handoff);

    function message(text) { notice.textContent = text; }
    function touch() { session.draft.changed = true; updateState(); }

    function updateState() {
      const item = session.draft;
      const dirty = session.dirty || item.changed;
      const busy = recorder.busy() || transferring;
      saveState.textContent = item.changed ? t.draft : dirty ? t.pending_export : session.records.length ? t.exported : "";
      saveState.dataset.dirty = String(dirty);
      cacheHint.textContent = volatileAudio.size ? t.audio_storage : t.cache_unavailable;
      cacheHint.hidden = session.cache && !volatileAudio.size;
      save.disabled = busy || !!drawing || !(item.note.trim() || item.attachments.length || item.annotations.length);
      cancel.hidden = !item.changed && !item.original;
      cancel.disabled = busy;
      exportButton.disabled = busy || (!session.records.length && !session.dirty);
    }

    function canLeave() {
      return !recorder.busy() && !transferring && (!session.draft.changed || window.confirm(t.discard_draft));
    }

    function addReference(selection) {
      if (!selection) { message(t.select_object); return; }
      const ref = scopeTarget(selection.id, selection.feature);
      if (!ref) { return; }
      const refs = session.draft.references;
      if (refs.some(old => old.layer_id === ref.layer_id && old.feature_id === ref.feature_id)) { return; }
      if (refs.length >= 100) { message(t.limit); return; }
      refs.push(ref);
      touch();
      updateEditor();
      message("");
    }

    function draw(group, shape) {
      const style = { color: "#8e483a", weight: 3, dashArray: "5 4", fillOpacity: .14,
        interactive: false, renderer: markRenderer, pane: paneName };
      return L.geoJSON(shape, { style, interactive: false,
        pointToLayer: (_, latlng) => L.circleMarker(latlng, { ...style, radius: 7, fillOpacity: .55 })
      }).addTo(group);
    }

    function startDrawing(shape) {
      if (session.draft.annotations.length >= 60) { message(t.limit); return; }
      stopDrawing();
      const shield = IMB.element("button", undefined, "imb-review-drawing");
      shield.type = "button";
      shield.setAttribute("aria-label", t.draw_on_map);
      drawing = { shape, points: [], shield, dragging: map.dragging.enabled() };
      if (drawing.dragging) { map.dragging.disable(); }
      shield.addEventListener("click", event => {
        event.stopPropagation();
        if (drawing.points.length >= MAX_VERTICES) { return; }
        const p = coordinate(event.detail === 0 ? map.getCenter() : map.mouseEventToLatLng(event));
        if (shape === "Point") { drawing.points = [p]; }
        else { drawing.points.push(p); }
        updateDrawing();
      });
      shield.addEventListener("keydown", event => {
        if (event.key === "Escape") { event.stopPropagation(); stopDrawing(); }
      });
      map.getContainer().append(shield);
      drawActions.hidden = false;
      drawButtons[SHAPES.indexOf(shape)].setAttribute("aria-pressed", "true");
      shield.focus({ preventScroll: true });
      updateDrawing();
    }

    function currentShape() {
      if (!drawing.points.length) { return null; }
      const { shape, points } = drawing;
      if (shape === "Point") { return { type: shape, coordinates: points[0] }; }
      return { type: shape, coordinates: shape === "Polygon" ? [[...points, points[0]]] : points.slice() };
    }

    function drawDraft() {
      preview.clearLayers();
      session.draft.annotations.forEach(shape => draw(preview, shape));
    }

    function updateDrawing() {
      drawDraft();
      const shape = currentShape();
      const valid = geometry(shape);
      const points = drawing.points;
      if (valid) { draw(preview, shape); }
      else if (points.length === 1) { draw(preview, { type: "Point", coordinates: points[0] }); }
      else if (points.length > 1) { draw(preview, { type: "LineString", coordinates: points }); }
      finish.disabled = !valid;
      undo.disabled = !points.length;
      message(t.draw_hint.replace("{count}", points.length));
      updateState();
    }

    function stopDrawing() {
      if (!drawing) { return; }
      const button = drawButtons[SHAPES.indexOf(drawing.shape)];
      const focused = document.activeElement === drawing.shield;
      drawing.shield.remove();
      if (drawing.dragging) { map.dragging.enable(); }
      drawing = null;
      drawActions.hidden = true;
      button.setAttribute("aria-pressed", "false");
      if (focused) { button.focus({ preventScroll: true }); }
      drawDraft();
      message("");
      updateState();
    }

    function finishDrawing() {
      const shape = currentShape();
      if (!geometry(shape)) { return; }
      session.draft.annotations.push(shape);
      stopDrawing();
      touch();
      updateEditor();
    }

    function clock(seconds, precise = false) {
      const time = Math.floor(seconds);
      const display = [Math.floor(time / 60), time % 60].map(n => String(n).padStart(2, "0")).join(":");
      return precise ? display + "." + Math.floor((seconds - time) * 10) : display;
    }

    function restoreView(view, version) {
      const result = map.imbOpinionView.restore(view, version === identity.data_version);
      if (result === "camera") { message(t.view_partial); }
      else { message(t.view_restored); }
    }

    function locate(target, candidate) {
      focus.clearLayers();
      if (candidate || match(target) === "matched") {
        const layer = layers.get(target.layer_id);
        const b = layer.source.bounds;
        const bounds = target.type === "object" ? draw(focus, featureFor(layer, target.feature_id)).getBounds()
          : b?.every(Number.isFinite) ? L.latLngBounds([b[1], b[0]], [b[3], b[2]]) : null;
        if (bounds?.isValid()) { map.fitBounds(bounds, { padding: [35, 35], maxZoom: 20, animate: false }); return; }
      }
      map.panTo([target.anchor[1], target.anchor[0]], { animate: false });
    }

    function revisit(item) {
      if (item.view) { restoreView(item.view, item.data_version); return; }
      const target = item.legacy?.target || item.references[0];
      if (target) { map.panTo([target.anchor[1], target.anchor[0]], { animate: false }); }
      else if (item.annotations[0]) {
        map.fitBounds(L.geoJSON(item.annotations[0]).getBounds(), { maxZoom: 18, animate: false });
      }
      message(t.view_missing);
    }

    function mediaPlayer(audio, version) {
      const node = IMB.element("div", undefined, "imb-review-audio");
      const player = document.createElement("audio");
      player.controls = true;
      player.hidden = true;
      const title = audio.duration === null ? t.audio_clip : t.audio_clip + " · " + clock(audio.duration);
      const play = button(null, t.play_audio, async () => {
        if (!await load()) { return; }
        await player.play().catch(() => {});
      });
      async function load() {
        const epoch = soundEpoch;
        if (player.src) { return true; }
        const blob = await store.read(audio);
        if (!active || epoch !== soundEpoch || !node.isConnected) { return false; }
        if (!blob) { message(t.audio_missing); return false; }
        const url = URL.createObjectURL(blob);
        urls.add(url);
        player.src = url;
        player.hidden = false;
        return true;
      }
      const download = button(null, t.download_audio, async () => {
        const blob = await store.read(audio);
        if (blob) { IMB.opinionDownload(blob, audio.filename); }
        else { message(t.audio_missing); }
      });
      node.append(IMB.element("span", title, "imb-review-hint"), row(play, download), player);
      if (audio.timeline.length) {
        const timeline = document.createElement("details");
        timeline.append(IMB.element("summary", t.timeline));
        const steps = IMB.element("ol");
        for (const step of audio.timeline) {
          const li = IMB.element("li");
          li.append(button(null, t.timeline_at.replace("{time}", clock(step.seconds, true)), async () => {
            restoreView(step.view, version);
            if (!await load()) { return; }
            const seek = () => { player.currentTime = step.seconds; };
            if (player.readyState > 0) { seek(); }
            else { player.addEventListener("loadedmetadata", seek, { once: true }); }
          }));
          steps.append(li);
        }
        timeline.append(steps);
        node.append(timeline);
      }
      return node;
    }

    function removeNewAudio(audio) {
      if (!session.draft.original?.attachments.some(item => item.id === audio.id)) {
        store.remove(audio.id);
        volatileAudio.delete(audio.id);
      }
    }

    function discardNewAudio() { session.draft.attachments.forEach(removeNewAudio); }

    function releasePlayers(host) {
      for (const player of host.querySelectorAll("audio")) {
        if (!player.src) { continue; }
        player.pause();
        URL.revokeObjectURL(player.src);
        urls.delete(player.src);
        player.removeAttribute("src");
      }
    }

    function updateEditor() {
      const item = session.draft;
      editorHeading.textContent = item.original ? t.edit : t.record_opinion;
      if (note.value !== item.note) { note.value = item.note; }
      if (!drawing) { drawDraft(); }
      links.replaceChildren(...item.references.map((ref, index) =>
        button(null, t.remove_link.replace("{name}", ref.label), () => {
          item.references.splice(index, 1); touch(); updateEditor();
        })));
      marks.replaceChildren(...item.annotations.map((shape, index) =>
        button(null, t.remove_annotation.replace("{name}", t[shape.type]).replace("{number}", index + 1), () => {
          item.annotations.splice(index, 1); touch(); updateEditor();
        })));
      if (item.annotations.length) {
        drawBox.hidden = false;
        drawToggle.setAttribute("aria-expanded", "true");
      }
      releasePlayers(audioDraft);
      audioDraft.replaceChildren(...item.attachments.map((audio, index) => {
        const wrap = mediaPlayer(audio, item.original?.data_version || identity.data_version);
        wrap.append(button(null, t.remove_audio, () => {
          if (recorder.busy() || !window.confirm(t.confirm_audio_delete)) { return; }
          removeNewAudio(audio);
          item.attachments.splice(index, 1);
          touch();
          updateEditor();
        }));
        return wrap;
      }));
      updateState();
    }

    function saveReview() {
      const current = session.draft;
      const old = current.original;
      if (save.disabled || (!old && session.records.length >= MAX_RECORDS)) { message(t.limit); return; }
      const now = new Date().toISOString();
      const item = { id: old?.id || IMB.opinionId(), note: current.note,
        references: current.references, annotations: current.annotations,
        view: old ? old.view : map.imbOpinionView.capture(), attachments: current.attachments, legacy: old?.legacy || null,
        data_version: old?.data_version || identity.data_version, created_at: old?.created_at || now, updated_at: now };
      if (old) {
        session.records[session.records.indexOf(old)] = item;
        for (const audio of old.attachments) {
          if (!item.attachments.some(kept => kept.id === audio.id)) { deleteAudioIfUnused(audio.id); }
        }
      } else { session.records.push(item); }
      session.draft = draft();
      linking = false;
      controls.hidden = true;
      linkToggle.setAttribute("aria-expanded", "false");
      drawBox.hidden = true;
      drawToggle.setAttribute("aria-expanded", "false");
      session.dirty = true;
      focus.clearLayers();
      persist();
      updateEditor();
      renderList();
      message(t.saved);
    }

    function deleteAudioIfUnused(id) {
      if (session.records.some(item => item.attachments.some(audio => audio.id === id))) { return; }
      store.remove(id);
      volatileAudio.delete(id);
    }

    function renderList() {
      releasePlayers(list);
      soundEpoch++;
      list.replaceChildren();
      savedMarks.clearLayers();
      const query = search.value.trim().toLocaleLowerCase();
      for (const item of session.records.slice().sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))) {
        item.annotations.forEach(shape => draw(savedMarks, shape));
        if (query && ![item.note, ...item.references.map(ref => ref.label)]
            .some(text => text.toLocaleLowerCase().includes(query))) { continue; }
        const li = IMB.element("li", undefined, "imb-review-item");
        li.dataset.reviewId = item.id;
        li.append(IMB.element("span", new Date(item.created_at).toLocaleString(payload.catalog.locale), "imb-review-hint"));
        li.append(IMB.element("p", item.note || (item.attachments.length ? t.audio_clip : t.annotation), "imb-review-original"));
        const edit = button(null, t.edit, () => {
          if (!canLeave()) { return; }
          discardNewAudio();
          stopDrawing();
          session.draft = { ...item, original: item, changed: false,
            references: item.references.slice(), annotations: item.annotations.slice(), attachments: item.attachments.slice() };
          updateEditor();
          note.focus();
        });
        const more = document.createElement("details");
        more.append(IMB.element("summary", t.details));
        if (!item.view) { more.append(IMB.element("p", t.view_missing, "imb-review-hint")); }
        for (const ref of item.references) {
          const status = match(ref);
          const title = IMB.element("span", ref.label + (status === "matched" ? "" : " · " + t[status]), "imb-review-hint");
          title.dataset.match = status;
          more.append(row(title, button(null, t.locate, () => locate(ref, false))));
          if (status === "recheck") { more.append(button(null, t.locate_candidate, () => locate(ref, true))); }
        }
        if (item.legacy) {
          more.append(IMB.element("p", t.previous.replace("{status}", t[item.legacy.status]), "imb-review-hint"));
        }
        const remove = button(null, t.remove, () => {
          if (recorder.busy() || transferring || !window.confirm(t.confirm_delete)) { return; }
          if (session.draft.original === item) {
            discardNewAudio();
            stopDrawing();
            session.draft = draft();
            updateEditor();
          }
          session.records = session.records.filter(existing => existing !== item);
          item.attachments.forEach(audio => deleteAudioIfUnused(audio.id));
          session.dirty = true;
          focus.clearLayers();
          persist();
          renderList();
        });
        more.append(remove);
        li.append(row(button(null, t.revisit, () => revisit(item)), edit));
        item.attachments.forEach(audio => li.append(mediaPlayer(audio, item.data_version)));
        li.append(more);
        list.append(li);
      }
      if (!list.children.length) {
        list.append(IMB.element("li", query ? t.no_matches : t.empty, "imb-review-empty"));
      }
      updateState();
    }

    async function exportReviews() {
      if (session.draft.changed || drawing) { message(t.save_first); return; }
      const data = new Blob([JSON.stringify(envelope(), null, 2) + "\n"], { type: "application/json" });
      if (data.size > LIMIT) { message(t.limit); return; }
      transferring = true;
      updateState();
      try {
        const files = new Map([["review.json", data]]);
        let missing = false;
        for (const audio of session.records.flatMap(item => item.attachments)) {
          const key = "audio/" + audio.filename;
          if (files.has(key)) { continue; }
          const blob = await store.read(audio);
          if (blob) { files.set(key, blob); }
          else { missing = true; }
        }
        if (files.size === 1) { IMB.opinionDownload(data, "review.json"); }
        else { IMB.opinionDownload(await IMB.opinionPack(files), "review.zip"); }
        session.dirty = missing;
        persist();
        message(missing ? t.audio_missing : t.export_done);
      } catch (_) { message(t.export_error); }
      finally { transferring = false; updateState(); }
    }

    function beforeUnload(event) {
      if (recorder.busy() || session.draft.changed || (session.dirty && (!session.cache || volatileAudio.size))) {
        event.preventDefault();
        event.returnValue = "";
      }
    }

    workspace.append(panel);
    app.classList.add("is-review-open");
    window.addEventListener("beforeunload", beforeUnload);
    updateEditor();
    renderList();
    collapse.focus({ preventScroll: true });
    return function () {
      if (recorder.busy() || transferring) {
        message(t.stop_to_close);
        return false;
      }
      active = false;
      stopDrawing();
      unsubscribe();
      window.removeEventListener("beforeunload", beforeUnload);
      for (const group of [savedMarks, preview, focus]) { map.removeLayer(group); }
      if (map.hasLayer(markRenderer)) { map.removeLayer(markRenderer); }
      releasePlayers(panel);
      urls.forEach(url => URL.revokeObjectURL(url));
      panel.remove();
      app.classList.remove("is-review-open");
      requestAnimationFrame(() => map.invalidateSize({ pan: false }));
    };
  }

  IMB.registerExtension({ name: "review", description: "description", enable });
}());

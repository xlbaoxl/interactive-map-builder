(function () {
  "use strict";
  const IMB = window.InteractiveMapBuilder;
  const fallbackLimit = 8 * 1024 * 1024;
  let database;

  function open() {
    database ||= new Promise((resolve, reject) => {
      const request = indexedDB.open("interactive-map-builder-audio", 1);
      request.onupgradeneeded = () => request.result.createObjectStore("chunks");
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
      request.onblocked = () => reject(new Error("audio storage busy"));
    });
    return database;
  }

  async function access(mode, work) {
    const db = await open();
    return new Promise((resolve, reject) => {
      const tx = db.transaction("chunks", mode);
      const request = work(tx.objectStore("chunks"));
      tx.oncomplete = () => resolve(request.result);
      tx.onabort = tx.onerror = () => reject(tx.error || request.error);
    });
  }

  function keys(id) {
    return IDBKeyRange.bound([id, 0], [id, Number.MAX_SAFE_INTEGER]);
  }

  IMB.opinionAudioStore = function (session) {
    const memory = session.audioMemory ||= new Map();
    return {
      async put(id, index, blob) {
        try {
          if (memory.has(id)) { throw new Error("using temporary storage"); }
          await access("readwrite", store => store.put(blob, [id, index]));
          return true;
        } catch (_) {
          const parts = memory.get(id) || [];
          parts.push(blob);
          memory.set(id, parts);
          return false;
        }
      },
      async read(item) {
        const saved = await access("readonly", store => store.getAll(keys(item.id))).catch(() => []);
        const blob = new Blob(saved.concat(memory.get(item.id) || []), { type: item.mime });
        return blob.size === item.bytes && blob.size > 0 ? blob : null;
      },
      async remove(id) {
        memory.delete(id);
        await access("readwrite", store => store.delete(keys(id))).catch(() => {});
      }
    };
  };

  const extensions = { webm: "webm", ogg: "ogg", mp4: "m4a", m4a: "m4a",
    aac: "aac", mpeg: "mp3", mp3: "mp3", wav: "wav", "x-wav": "wav", flac: "flac" };

  IMB.opinionAudioExtension = function (mime) {
    const match = /^audio\/([a-z0-9-]+)(?:;[\w="., ;+-]+)?$/i.exec(mime || "");
    return match && extensions[match[1].toLowerCase()] || "";
  };

  IMB.opinionId = function () {
    return Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join("");
  };

  IMB.opinionDownload = function (blob, filename) {
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 30000);
  };

  IMB.opinionRecorder = function (map, store, callbacks) {
    let pending = false;
    let current = null;
    let settle;
    let timer;

    function elapsed(take) { return Math.max(0, (performance.now() - take.start) / 1000); }

    function mark(force = false) {
      if (!current || current.recorder.state !== "recording") { return; }
      const view = map.imbOpinionView.capture();
      const previous = current.timeline.at(-1);
      if (current.timeline.length >= 4000) { return; }
      if (force || !previous || JSON.stringify(view) !== JSON.stringify(previous.view)) {
        current.timeline.push({ seconds: previous ? Math.round(elapsed(current) * 100) / 100 : 0, view });
      }
    }

    function schedule() {
      clearTimeout(settle);
      settle = setTimeout(mark, 550);
    }

    function controlChanged(event) {
      if (event.target.closest("#imb-sidebar, #imb-filters, #imb-search, #imb-layer-options, #imb-basemap-options")) {
        schedule();
      }
    }

    function stop() {
      if (current?.recorder.state === "recording") {
        clearTimeout(settle);
        mark();
        current.duration = elapsed(current);
        current.recorder.stop();
        callbacks.state("finishing", current.duration);
      }
    }

    return {
      busy: () => pending || !!current,
      recording: () => current?.recorder.state === "recording",
      mark: () => mark(true),
      stop,
      async start() {
        if (pending || current) { return; }
        if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
          callbacks.error("audio_unavailable");
          return;
        }
        pending = true;
        callbacks.state("permission", 0);
        let stream;
        try {
          stream = await navigator.mediaDevices.getUserMedia({ audio: true });
          const recorder = new MediaRecorder(stream, { audioBitsPerSecond: 64000 });
          const take = { id: IMB.opinionId(), recorder, timeline: [], start: performance.now(),
            index: 0, bytes: 0, fallbackBytes: 0, writes: Promise.resolve() };
          recorder.ondataavailable = event => {
            if (!event.data.size) { return; }
            take.bytes += event.data.size;
            take.mime ||= event.data.type;
            const index = take.index++;
            take.writes = take.writes.then(async () => {
              if (await store.put(take.id, index, event.data)) { return; }
              take.fallbackBytes += event.data.size;
              callbacks.error("audio_storage");
              if (take.fallbackBytes >= fallbackLimit) { stop(); }
            });
          };
          recorder.onerror = () => {
            callbacks.error("audio_interrupted");
            stop();
          };
          recorder.onstop = async () => {
            const duration = take.duration ?? elapsed(take);
            clearInterval(timer);
            clearTimeout(settle);
            map.off("moveend zoomend layeradd layerremove", schedule);
            document.removeEventListener("change", controlChanged, true);
            document.removeEventListener("input", controlChanged, true);
            stream.getTracks().forEach(track => track.stop());
            await take.writes;
            current = null;
            callbacks.state("idle", 0);
            const mime = take.mime || recorder.mimeType;
            const extension = IMB.opinionAudioExtension(mime);
            if (!take.bytes || !extension) {
              await store.remove(take.id);
              callbacks.error("audio_unavailable");
              return;
            }
            callbacks.complete({ id: take.id, kind: "audio", mime, bytes: take.bytes,
              filename: take.id + "." + extension, duration: Math.round(duration * 100) / 100,
              timeline: take.timeline }, take.fallbackBytes > 0);
          };
          recorder.start(1000);
          take.start = performance.now();
          current = take;
          mark(true);
          map.on("moveend zoomend layeradd layerremove", schedule);
          document.addEventListener("change", controlChanged, true);
          document.addEventListener("input", controlChanged, true);
          callbacks.state("recording", 0);
          timer = setInterval(() => {
            if (recorder.state === "recording") { callbacks.state("recording", elapsed(take)); }
          }, 250);
        } catch (error) {
          if (stream) { stream.getTracks().forEach(track => track.stop()); }
          callbacks.state("idle", 0);
          callbacks.error(error.name === "NotAllowedError" ? "audio_denied" : "audio_unavailable");
        } finally {
          pending = false;
        }
      }
    };
  };
}());

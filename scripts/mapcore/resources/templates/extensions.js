(function () {
  "use strict";
  const IMB = window.InteractiveMapBuilder;
  const modules = [];
  IMB.registerExtension = function (extension) { modules.push(extension); };

  IMB.mountExtensions = function (map, strings, getContext) {
    const host = IMB.element("div", undefined, "imb-extension-settings");
    const gear = IMB.element("button", undefined, "imb-icon-button imb-settings-trigger");
    gear.type = "button";
    gear.setAttribute("aria-label", strings.settings);
    gear.title = strings.settings;
    gear.setAttribute("aria-expanded", "false");
    gear.setAttribute("aria-controls", "imb-extension-popover");
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(svg.namespaceURI, "path");
    path.setAttribute("d", "M9.4 4.8 10 2.8h4l.6 2 1.5.9 2-.5 2 3.5-1.4 1.5v1.8l1.4 1.5-2 3.5-2-.5-1.5.9-.6 2h-4l-.6-2-1.5-.9-2 .5-2-3.5 1.4-1.5v-1.8L3.9 8.7l2-3.5 2 .5 1.5-.9Z M15 11.1a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z");
    svg.append(path);
    gear.append(svg);
    const popover = IMB.element("section", undefined, "imb-extension-popover");
    popover.id = "imb-extension-popover";
    popover.hidden = true;
    popover.setAttribute("aria-label", strings.settings);
    popover.append(IMB.element("h2", strings.extensions));

    function show(open, returnFocus) {
      popover.hidden = !open;
      gear.setAttribute("aria-expanded", String(open));
      if (open) { popover.querySelector("input")?.focus(); }
      else if (returnFocus) { gear.focus(); }
    }

    modules.forEach(function (module) {
      const session = {};
      let stop = null;
      const row = IMB.element("label", undefined, "imb-extension-option");
      const copy = IMB.element("span", undefined, "imb-extension-option-copy");
      copy.append(IMB.element("strong", strings[module.name]), IMB.element("small", strings[module.description]));
      const toggle = document.createElement("input");
      toggle.type = "checkbox";
      toggle.id = "imb-extension-" + module.name;
      toggle.setAttribute("role", "switch");
      row.append(copy, toggle);
      popover.append(row);
      toggle.addEventListener("change", function () {
        if (toggle.checked && !stop) {
          stop = module.enable(map, strings, getContext(), session);
          show(false, false);
        } else if (!toggle.checked && stop) {
          if (stop() === false) {
            toggle.checked = true;
            show(false, false);
            return;
          }
          stop = null;
          show(false, true);
        }
        gear.classList.toggle("is-extension-active", Boolean(popover.querySelector("input:checked")));
      });
    });

    gear.addEventListener("click", function () { show(popover.hidden, false); });
    host.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && !popover.hidden) {
        event.stopPropagation();
        show(false, true);
      }
    });
    document.addEventListener("pointerdown", function (event) {
      if (!popover.hidden && !host.contains(event.target)) { show(false, false); }
    });
    host.append(gear, popover);
    document.querySelector(".imb-header").append(host);
  };
}());

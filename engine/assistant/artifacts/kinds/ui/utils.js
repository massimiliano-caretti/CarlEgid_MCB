// @/lib/utils: cn(...inputs) as shadcn/ui writes it, twMerge(clsx(inputs)) on the vendored clsx and tailwind-merge
// (strings, arrays and {name: condition} objects; of two Tailwind classes of one group the later wins: cn("px-2",
// "px-4") is "px-4"), each name once as the core's cn gives it. The core's cn stays when they did not load.
(function (ui) {
  "use strict";
  var clsx = window.clsx, merge = window.tailwindMerge;
  if (typeof clsx !== "function" || !merge || typeof merge.twMerge !== "function") return;
  ui.utils = {
    cn: function () {
      var seen = {};
      return merge.twMerge(clsx.apply(null, arguments)).split(" ").filter(function (name) {
        if (!name || seen[name]) return false;
        seen[name] = true;
        return true;
      }).join(" ");
    }
  };
})(window.CarlEgidUI);

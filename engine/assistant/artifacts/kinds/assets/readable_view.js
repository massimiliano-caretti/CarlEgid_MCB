// The first view of a map, a diagram or a canvas, readable at first sight (the concept map, project map, whiteboard,
// design and mermaid kinds inline it before their own script). One rule for all of them:
//   1. the whole content in view, when its main text is then at least READABLE CSS px on screen;
//   2. else the main text at a readable size, at most the natural one (zoom 1) unless the width fits only above it:
//      the whole width when it fits that way (one direction to pan), else the part around `anchor` (the start
//      node, the root idea; the top-left corner by default), with no empty margin beyond the content's own edges.
// "Fit all" (`whole`) is rule 1 without the condition: every part in view, however small.
//   CarlEgidReadableView.view(box, room, options) -> {z, x, y, whole}
//     box      {x, y, w, h}: the content, in its own units
//     room     {w, h}: the area on screen, in CSS px
//     options  text     the main text's size in content units (0 or none: no text, rule 1 always)
//              pad      the free margin kept around the content, in px (default 16)
//              min, max the zoom's bounds for rule 1 (default 0.02 and 1)
//              natural  the zoom rule 2 does not go above to fit the width (default 1)
//              limit    the zoom rule 2 never goes above, whatever the text (default 8)
//              anchor   {x, y} in content units: where rule 2 starts (default the top-left corner)
//              whole    true: rule 1, however small
//     z, x, y  the zoom and the screen position of the content's origin (screen = x + point * z), `whole` true when
//              everything is in view
//   CarlEgidReadableView.mainText(sizes)   the size most of the text is set in: [{size, chars}] -> the median size
//                                           weighted by characters (0 when there is no text)
//   CarlEgidReadableView.READABLE          13 (CSS px)
(function (root) {
  "use strict";
  var READABLE = 13;

  function clamp(value, low, high) { return Math.max(low, Math.min(high, value)); }

  // where the content's origin goes on one axis: centred when it fits, else the anchor centred but the content's
  // edges never inside the margin (no empty band beyond them)
  function axis(start, length, anchor, z, room, pad) {
    if (length * z <= room - 2 * pad) return room / 2 - (start + length / 2) * z;
    return clamp(room / 2 - anchor * z, room - pad - (start + length) * z, pad - start * z);
  }

  function view(box, room, options) {
    var o = options || {}, pad = o.pad === undefined ? 16 : o.pad;
    var low = o.min || 0.02, high = o.max || 1, natural = o.natural || 1, text = o.text > 0 ? o.text : 0;
    var bw = Math.max(1, box.w || 0), bh = Math.max(1, box.h || 0);
    var rw = Math.max(1, room.w - 2 * pad), rh = Math.max(1, room.h - 2 * pad);
    var all = clamp(Math.min(rw / bw, rh / bh), low, high);
    if (o.whole || !text || all * text >= READABLE) {
      return { z: all, x: room.w / 2 - (box.x + bw / 2) * all, y: room.h / 2 - (box.y + bh / 2) * all, whole: true };
    }
    var z = Math.min(o.limit || 8, Math.max(READABLE / text, Math.min(rw / bw, natural)));
    var at = o.anchor || { x: box.x, y: box.y };
    return { z: z, x: axis(box.x, bw, at.x, z, room.w, pad), y: axis(box.y, bh, at.y, z, room.h, pad),
             whole: bw * z <= rw && bh * z <= rh };
  }

  function mainText(sizes) {
    var list = (sizes || []).filter(function (one) { return one && one.size > 0 && one.chars > 0; });
    if (!list.length) return 0;
    list.sort(function (a, b) { return a.size - b.size; });
    var total = list.reduce(function (sum, one) { return sum + one.chars; }, 0), seen = 0;
    for (var i = 0; i < list.length; i++) {
      seen += list[i].chars;
      if (seen * 2 >= total) return list[i].size;
    }
    return list[list.length - 1].size;
  }

  root.CarlEgidReadableView = { view: view, mainText: mainText, READABLE: READABLE };
})(window);

/* Unreal bakes a grey board into a Content Browser thumbnail wherever the asset is see-through:
 * always 16 x 16 fields in the same two greys, stretched to the thumbnail's shape. This turns it
 * back into transparency. */
(function () {
  "use strict";
  var FIELDS = 16, GREYS = [128, 64]; // the first field is a light one
  // How far a colour may be from the board's grey (most thumbnails are JPEGs): board, or partly board.
  var SAME = 14, ALIKE = 28;

  /* For every pixel of one side: is its field odd, is the next field near, do two fields share it. */
  function layout(size) {
    var out = [], field = size / FIELDS;
    for (var i = 0; i < size; i++) {
      var at = (i + 0.5) / field, n = Math.floor(at), edge = Math.min(at - n, n + 1 - at) * field;
      out.push({ odd: n & 1, near: edge < Math.min(2, field / 4), shared: edge < 0.5 });
    }
    return out;
  }

  function away(px, o, grey) {
    return Math.max(Math.abs(px[o] - grey), Math.abs(px[o + 1] - grey), Math.abs(px[o + 2] - grey));
  }

  /* Clears the board in RGBA pixels; false (and nothing changed) when there is none. */
  function clearBoard(px, w, h) {
    var cols = layout(w), rows = layout(h), off = new Uint8Array(w * h), right = [0, 0], wrong = 0, x, y, i;
    for (y = 0; y < h; y++) for (x = 0; x < w; x++) {
      i = y * w + x;
      var odd = cols[x].odd ^ rows[y].odd, here = away(px, i * 4, GREYS[odd]), other = away(px, i * 4, GREYS[odd ^ 1]);
      if (cols[x].near || rows[y].near) here = Math.min(here, other);
      else if (here <= 6) right[odd]++;
      else if (other <= 6) wrong++;
      off[i] = here;
    }
    // Grey art has both greys anywhere; the board has each in its own fields.
    if (Math.min(right[0], right[1]) < Math.max(8, w * h * 0.002) || right[0] + right[1] < wrong * 4) return false;

    // Grey art can come close by chance as well, but only the board runs on across light and dark fields.
    var state = new Uint8Array(w * h), queue = new Int32Array(w * h), BOARD = 2, head, tail; // 1 = looked at
    function mixed(x, y) { // a pixel shared by two fields holds a mix of both greys
      var o = (y * w + x) * 4, green = px[o + 1];
      return (cols[x].shared || rows[y].shared) && green > GREYS[1] && green < GREYS[0] && away(px, o, green) <= SAME;
    }
    function join(x, y) { // false: not the board's grey, but maybe a line to step over
      if (x < 0 || y < 0 || x >= w || y >= h) return true;
      var at = y * w + x;
      if (off[at] > SAME) return !mixed(x, y);
      if (!state[at]) { state[at] = 1; queue[tail++] = at; }
      return true;
    }
    for (var start = 0; start < off.length; start++) {
      if (state[start] || off[start] > SAME) continue;
      var seen = [0, 0];
      head = tail = 0;
      join(start % w, Math.floor(start / w));
      while (head < tail) {
        i = queue[head++]; x = i % w; y = (i - x) / w;
        if (!cols[x].near && !rows[y].near) seen[cols[x].odd ^ rows[y].odd]++;
        if (!join(x + 1, y)) join(x + 2, y);
        if (!join(x - 1, y)) join(x - 2, y);
        if (!join(x, y + 1)) join(x, y + 2);
        if (!join(x, y - 1)) join(x, y - 2);
      }
      if (Math.min(seen[0], seen[1]) >= Math.max(3, (seen[0] + seen[1]) / 10)) while (head) state[queue[--head]] = BOARD;
    }
    for (y = 0; y < h; y++) for (x = 0; x < w; x++) {
      i = y * w + x;
      if (state[i] === BOARD) { px[i * 4 + 3] = 0; continue; }
      var mix = mixed(x, y), beside = false;
      if (!mix && off[i] >= ALIKE) continue;
      for (var dy = -1; dy <= 1; dy++) for (var dx = -1; dx <= 1; dx++) {
        if (x + dx >= 0 && x + dx < w && y + dy >= 0 && y + dy < h && state[i + dy * w + dx] === BOARD) beside = true;
      }
      if (beside) px[i * 4 + 3] = mix ? 0 : Math.round(255 * Math.max(0, off[i] - SAME) / (ALIKE - SAME));
    }
    return true;
  }

  /* The picture without its board (a canvas), or the picture itself when it has none. */
  function clean(img) {
    try {
      var w = img.naturalWidth, h = img.naturalHeight, canvas = document.createElement("canvas");
      canvas.width = w; canvas.height = h;
      var ctx = canvas.getContext("2d", { willReadFrequently: true });
      ctx.drawImage(img, 0, 0);
      var data = ctx.getImageData(0, 0, w, h);
      if (!clearBoard(data.data, w, h)) return img;
      ctx.putImageData(data, 0, 0);
      canvas.naturalWidth = w; canvas.naturalHeight = h;
      return canvas;
    } catch (e) { return img; }
  }

  window.UassetThumbnail = { clean: clean, clearBoard: clearBoard };
})();

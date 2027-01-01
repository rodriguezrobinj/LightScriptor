"""El JavaScript y el CSS que la vista mete en la página del libro: páginas, desplazamiento, marcas, notas y modo oscuro."""

# El capítulo seguido, con barra de desplazamiento; una «página» es lo que cabe en la vista. Las imágenes caben en
# ella, como en los lectores, que nunca las parten
SCROLLED = """
html { margin: 0 !important; padding: 0 !important; }
body { box-sizing: border-box !important; margin: 0 !important; padding: %(pad_y)spx %(pad_x)spx !important; }
img, svg, video { -webkit-user-drag: none !important; max-width: 100%% !important;
                  max-height: calc(100vh - %(pad_y2)spx) !important; object-fit: contain; }
.pagina-completa > svg { max-height: 100vh !important; }
"""
# Un capítulo que es solo una ilustración (PAGE_JS le pone la clase): una página. Los márgenes del libro sobre la imagen,
# que ya ocupa el alto de la vista, daban otra en blanco
PLATE = """
html.lnc-lamina body * { margin-top: 0 !important; margin-bottom: 0 !important; }
html.lnc-lamina:not(.lnc-paginada) body:has(.pagina-completa) { padding-top: 0 !important; padding-bottom: 0 !important; }
"""
# Paginado, como un lector: el capítulo en columnas de una pantalla de ancho, que se pasan de lado. Los márgenes de la
# página, en el relleno del <html> (se repite en cada columna); la ilustración a página completa, en su columna
PAGED = """
html { box-sizing: border-box !important; height: 100vh !important; margin: 0 !important;
       padding: %(pad_y)spx %(pad_x)spx !important; column-width: calc(100vw - %(pad_x2)spx) !important;
       column-gap: %(pad_x2)spx !important; column-fill: auto !important; overflow: hidden !important; }
body { margin: 0 !important; padding: 0 !important; }
img, svg, video { -webkit-user-drag: none !important; max-width: 100%% !important; break-inside: avoid;
                  max-height: calc(100vh - %(pad_y2)spx) !important; object-fit: contain; }
.pagina-completa { break-before: column; break-after: column; height: calc(100vh - %(pad_y2)spx) !important;
                   padding: 0 !important; }
.pagina-completa > svg { max-height: 100%% !important; }
"""
# La posición de la vista, para la barra de Qt, ‹ › y «Página n de m»: paginada va de lado, pero se cuenta como si
# fuera hacia abajo (una página = un alto de ventana), así lo de fuera no distingue un modo del otro. La rueda pasa
# de página en página
FLOW_JS = """
(function (paged) {
  window.lncPaged = paged;
  document.documentElement.classList.toggle('lnc-paginada', paged);
  function W() { return window.innerWidth || 1; }
  function H() { return window.innerHeight || 1; }
  // Con columnas, el relleno derecho del <html> no cuenta para el desplazamiento: la última página no llegaba a su
  // sitio y su ilustración salía corrida. Una marca al final de la última columna le da el ancho que falta; solo
  // avanza (quitarla para medir recortaba el desplazamiento) y se quita al cambiar el tamaño, que repagina
  function pages() {
    var e = document.documentElement, end = document.getElementById('lnc-fin');
    var n = Math.max(1, Math.round(e.scrollWidth / W()));
    if (!end) {
      end = document.createElement('div');
      end.id = 'lnc-fin';
      e.appendChild(end);
    }
    end.style.cssText = 'position:absolute;top:0;width:1px;height:1px;left:' + (n * W() - 1) + 'px';
    return n;
  }
  if (paged && !window.lncFit) {
    window.lncFit = true;
    addEventListener('resize', function () {
      var end = document.getElementById('lnc-fin');
      if (end) end.remove();
    });
  }
  window.lncTop = function () { return paged ? Math.round(window.scrollX / W()) * H() : window.scrollY; };
  window.lncHeight = function () {
    return paged ? pages() * H() : document.documentElement.scrollHeight;
  };
  window.lncTo = function (v) {
    if (paged) {
      pages();
      window.scrollTo(Math.max(0, Math.round(v / H())) * W(), 0);
    } else window.scrollTo(0, v);
  };
  window.lncPageOf = function (el) {  // +1: el borde izquierdo de una columna cae justo en su página
    var r = el.getBoundingClientRect();
    return paged ? Math.floor((r.left + window.scrollX + 1) / W()) : Math.floor((r.top + window.scrollY) / H());
  };
  if (paged && !window.lncWheel) {
    window.lncWheel = true;
    var last = 0;
    addEventListener('wheel', function (e) {
      e.preventDefault();
      var d = e.deltaY || e.deltaX, now = Date.now();
      if (!d || now - last < 250) return;  // un panel táctil manda muchos: uno por página
      last = now;
      window.lncTo(window.lncTop() + (d > 0 ? H() : -H()));
    }, {passive: false});
  }
  return true;
})(%s)
"""
# Ir a la posición v de la barra, también en la hoja web (sin FLOW_JS)
SCROLL_TO = "(window.lncTo || function (v) { window.scrollTo(0, v); })"
# Ilustración a página completa (convert._full_page_block): empieza en una «página» de la vista (un alto de ventana
# desde arriba) y la llena entera, como su página en el lector; las imágenes y letras que cargan después la mueven: se
# recoloca, y MARK_JS la recoloca antes de ir (sin ResizeObserver: cambiar el margen desde él avisaba de un bucle)
PAGE_JS = """
(function () {
  // Una imagen sin texto al lado va al borde de su renglón: apoyada en la línea de las letras quedaba debajo un hueco
  // de unos píxeles, y la ilustración a toda la vista ocupaba dos páginas
  function plates() {
    var pics = Array.prototype.filter.call(document.body.querySelectorAll('img, svg'), function (e) {
      return !e.parentElement.closest('svg');
    });
    pics.forEach(function (e) {
      if (!e.parentElement.textContent.trim()) e.style.setProperty('vertical-align', 'top', 'important');
    });
    document.documentElement.classList.toggle('lnc-lamina', pics.length === 1 && !document.body.innerText.trim());
  }
  function align() {
    plates();
    if (window.lncPaged) return;  // en columnas, break-before ya la pone en su página
    var h = window.innerHeight;
    document.querySelectorAll('.pagina-completa').forEach(function (e) {
      // relleno arriba y no margen: el margen se juntaba con el del párrafo de antes y quedaba corto
      var top = e.getBoundingClientRect().top + window.scrollY;
      var gap = (h - top % h) % h;
      if (Math.abs(gap - (parseFloat(e.style.paddingTop) || 0)) > 0.5) e.style.paddingTop = gap + 'px';
    });
  }
  if (!window.lncPages) {
    window.lncPages = align;
    addEventListener('load', align);
    addEventListener('resize', align);
    if (document.fonts) document.fonts.ready.then(align);  // la letra incrustada llega tarde y alarga el texto
    document.querySelectorAll('img, image').forEach(function (i) { if (!i.complete) i.addEventListener('load', align); });
  }
  align();
  return true;
})()
"""
# Hoja web en modo oscuro: como DARK, sobre la hoja (recuadros, tablas diseñadas, resaltados y colores de texto intactos)
SHEET_DARK = """
html, body { background: #1a1a1a !important; color: #ececec !important; }
#lnc-sheet, #lnc-sheet *:not(img):not(svg):not(image):not(.marco):not(.marco *):not(.brk):not(.brk *):not(.lnc-break):not(.lnc-break *):not(hr.separador):not(table.lnc-word):not(table.lnc-word *):not(p.tabla.juego):not(p.tabla.juego *):not(p.tabla[style]):not(p.tabla[style] *):not(p.tabla .lnc-cell[style*="background-color"]):not(p.tabla .lnc-cell[style*="background-color"] *):not(mark):not(mark *):not(span[style*="background"]):not(span[style*="background"] *):not(span[style*="color"]):not(span[style*="color"] *) {
  color: #ececec !important; background-color: transparent !important; border-color: #555555 !important; }
#lnc-sheet table.lnc-word { color: #1a1a1a; }
#lnc-sheet mark, #lnc-sheet span[style*="background-color"]:not([style*="background-color: transparent"]):not([style*="; color"]):not([style*=";color"]):not([style^="color"]) { color: #1a1a1a !important; }
#lnc-sheet a { color: #8fb4ff !important; }
"""
# Chromium avisa de su desplazamiento por la consola (sin QWebChannel): la barra de Qt de fuera lo sigue
SCROLL_JS = """
(function () {
  if (window.lncScroll) return true;
  window.lncScroll = true;
  // La primera letra a la vista: [n.º de su nodo de texto, posición]. Con otro lector u otro desplazamiento, la
  // página nueva vuelve a ella (PLACE_PAGE_JS) y no al principio del capítulo
  function place() {
    if (!document.body || !document.caretRangeFromPoint) return [-1, 0];
    var W = window.innerWidth, H = window.innerHeight;
    for (var y = 4; y < H; y += 12) for (var x = 1; x < 4; x++) {
      var r = document.caretRangeFromPoint(W * x / 4, y), node = r && r.startContainer;
      if (!node || node.nodeType !== 3 || !node.data.trim()) continue;
      // en el margen de la página, el punto da la letra más cercana de cualquier columna: solo una a la vista
      var b = r.getBoundingClientRect();
      if (b.right <= 0 || b.left >= W || b.bottom <= 0 || b.top >= H) continue;
      var w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT), n = 0;
      while (w.nextNode()) { if (w.currentNode === node) return [n, r.startOffset]; n++; }
    }
    return [-1, 0];
  }
  function report() {
    var top = window.lncTop ? window.lncTop() : window.scrollY;
    var height = window.lncHeight ? window.lncHeight() : document.documentElement.scrollHeight;
    var at = place();
    console.log('lnc-scroll ' + Math.round(top) + ' ' + Math.round(height) + ' ' + window.innerHeight + ' ' +
                at[0] + ' ' + at[1]);
  }
  window.lncReport = report;  // paginada, el alto del cuerpo no cambia al cargar: go() avisa
  addEventListener('scroll', report, {passive: true});
  addEventListener('resize', report);
  try { new ResizeObserver(report).observe(document.body || document.documentElement); } catch (e) {}
  report();
  return true;
})()
"""
# Página de la letra que recordó SCROLL_JS (place), o -1 si ya no está
PLACE_PAGE_JS = """
(function (n, off) {
  var w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT), node = null;
  for (var i = 0; i <= n && w.nextNode(); i++) node = w.currentNode;
  if (!node || i <= n) return -1;
  var r = document.createRange();
  r.setStart(node, Math.min(off, node.data.length));
  r.setEnd(node, Math.min(off + 1, node.data.length));
  var b = r.getClientRects()[0] || r.getBoundingClientRect();
  return window.lncPaged ? Math.floor((b.left + window.scrollX + 1) / window.innerWidth)
                         : Math.floor((b.top + window.scrollY) / window.innerHeight);
})(%s, %s)
"""
# Clic en un párrafo de la vista del EPUB (solo se mira): su texto, para llevar ahí la hoja y las demás vistas
CLICK_JS = """
(function () {
  if (window.lncClick) return true;
  window.lncClick = true;
  document.addEventListener('click', function (e) {
    var own = e.target.closest && e.target.closest('[data-lnc]');  // sellado (convert._stamp): su línea, sin adivinar
    if (own) {
      console.log('lnc-line ' + own.getAttribute('data-lnc'));
      return;
    }
    var pic = e.target.closest && e.target.closest('img, svg');  // una ilustración: su número, como en MARK_JS
    if (pic) {
      console.log('lnc-pick ' + Array.prototype.indexOf.call(document.body.querySelectorAll('img, svg'), pic));
      return;
    }
    var b = e.target.closest && e.target.closest('p, h1, h2, h3, h4, h5, h6, li, blockquote, figcaption');
    if (b) console.log('lnc-click ' + b.textContent.replace(/\\s+/g, ' ').trim().slice(0, 200));
  });
  return true;
})()
"""
# Notas emergentes, como en un lector: un clic en la llamada (epub:type o role «noteref») pide la nota a Python, que la
# saca del EPUB (también de otro archivo, notas.xhtml), y sale en un recuadro bajo la llamada. Los demás enlaces no
# se siguen: la vista se quedaba en otro archivo. Clic fuera o Esc la cierran
NOTE_JS = """
(function () {
  if (window.lncNotes) return true;
  window.lncNotes = true;
  function close() { var n = document.getElementById('lnc-note'); if (n) n.remove(); }
  function noteref(a) {
    var t = (a.getAttributeNS('http://www.idpf.org/2007/ops', 'type') || a.getAttribute('epub:type') || '') + ' ' +
            (a.getAttribute('role') || '');
    return /noteref/.test(t);
  }
  document.addEventListener('click', function (e) {
    var inNote = e.target.closest && e.target.closest('#lnc-note');
    var a = e.target.closest && e.target.closest('a[href]');
    if (!inNote) close();
    if (!a) return;
    e.preventDefault();
    if (inNote || !noteref(a)) return;
    window.lncNoteLink = a;
    console.log('lnc-note ' + a.getAttribute('href'));
  }, true);
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') close(); });
  window.lncShowNote = function (html, dark) {
    close();
    var a = window.lncNoteLink;
    if (!a || !html) return false;
    var box = document.createElement('div');
    box.id = 'lnc-note';
    try { box.innerHTML = html; } catch (e) { box.textContent = html.replace(/<[^>]*>/g, ''); }
    var r = a.getBoundingClientRect(), root = document.documentElement.getBoundingClientRect();
    box.style.cssText = 'position:absolute;z-index:20;box-sizing:border-box;max-width:min(92vw,32em);' +
      'padding:0.6em 0.9em;border-radius:6px;font-size:0.9em;line-height:1.4;text-indent:0;' +
      'box-shadow:0 4px 16px rgba(0,0,0,0.35);border:1px solid ' + (dark ? '#555' : '#bbb') + ';' +
      'background:' + (dark ? '#222' : '#fff') + ';color:' + (dark ? '#ddd' : '#222') + ';';
    document.documentElement.appendChild(box);  // fuera del <body>: el modo oscuro no la vuelve transparente
    var base = window.lncPaged ? Math.floor((r.left - root.left) / window.innerWidth) * window.innerWidth : 0;
    var left = Math.max(base + 8, Math.min(r.left - root.left - 20,
                                           base + document.documentElement.clientWidth - box.offsetWidth - 8));
    box.style.left = left + 'px';
    box.style.top = (r.bottom - root.top + 6) + 'px';
    var below = r.bottom + 6 + box.offsetHeight;
    if (below > window.innerHeight && r.top > box.offsetHeight + 12)  // sin sitio debajo: encima
      box.style.top = (r.top - root.top - box.offsetHeight - 6) + 'px';
    return true;
  };
  return true;
})()
"""
# El párrafo del cursor en la vista del EPUB: recuadrado como en el panel del original, y a la vista
# El párrafo n.º nth cuyas letras contienen t (solo las letras: la tipografía cambia comillas y rayas, y una nota o un
# <br/> parten el texto). Sin letras («—…», «※ ・ ※»), los párrafos sin letras
FIND_JS = """
window.lncFind = function (t, nth) {
  var all = document.body.querySelectorAll('p, h1, h2, h3, h4, h5, h6, li, blockquote, figcaption, div, td, th');
  var found = [];
  for (var i = 0; i < all.length; i++) {
    var e = all[i], letters = e.textContent.toLowerCase().replace(/[^\\p{L}]+/gu, '');
    if (t ? letters.indexOf(t) >= 0 : !letters && e.textContent.trim() && !e.querySelector('img, svg')) found.push(e);
  }
  // el de más dentro: un <div> que envuelve el capítulo también contiene el texto
  found = found.filter(function (e) { return !found.some(function (o) { return o !== e && e.contains(o); }); });
  return found[Math.min(nth, found.length - 1)] || null;
};
"""
# El marco de una ilustración, aparte y sobre lo dibujado: con outline, el libro lo recortaba (overflow: hidden) y solo se
# veía la raya de abajo, a todo lo ancho, porque la caja de la imagen es más ancha que su dibujo (object-fit)
FRAME_JS = """
window.lncFramed = function (pic, color) {
  var f = document.createElement('div');
  f.id = 'lnc-marco';
  f.style.cssText = 'position:absolute;pointer-events:none;box-sizing:border-box;margin:0;padding:0;z-index:9;' +
                    'background:none;border:3px solid ' + color;
  function place() {
    var r = pic.getBoundingClientRect(), root = document.documentElement.getBoundingClientRect();
    var x = r.left, y = r.top, w = r.width, h = r.height, inner = pic.querySelectorAll('image');
    if (inner.length === 1) {  // <svg> con la imagen dentro: lo que se ve de ella
      var i = inner[0].getBoundingClientRect();
      x = Math.max(r.left, i.left); y = Math.max(r.top, i.top);
      w = Math.min(r.right, i.right) - x; h = Math.min(r.bottom, i.bottom) - y;
    } else if (pic.naturalWidth) {
      var s = Math.min(w / pic.naturalWidth, h / pic.naturalHeight);
      w = pic.naturalWidth * s; h = pic.naturalHeight * s;
      x += (r.width - w) / 2; y += (r.height - h) / 2;
    }
    f.style.left = (x - root.left) + 'px'; f.style.top = (y - root.top) + 'px';
    f.style.width = Math.max(0, w) + 'px'; f.style.height = Math.max(0, h) + 'px';
  }
  document.documentElement.appendChild(f);
  place();
  var watch = new ResizeObserver(place);  // la imagen llega tarde, y otro ancho del panel la mueve
  watch.observe(pic); watch.observe(document.body);
  return function () { watch.disconnect(); f.remove(); };
};
"""
MARK_JS = FIND_JS + FRAME_JS + """
(function (t, color, nth, img, line, reveal, also) {
  if (!document.body) return false;  // a medio cargar: la marca llega con la página
  (window.lncAlso || []).forEach(function (e) { e.style.outline = ''; });
  window.lncAlso = also.map(function (n) { return document.querySelector('[data-lnc="' + n + '"]'); }).filter(Boolean);
  window.lncAlso.forEach(function (e) { e.style.outline = '2px solid ' + color; e.style.outlineOffset = '1px'; });
  if (window.lncMarked) { window.lncMarked.style.outline = ''; window.lncMarked = null; }
  if (window.lncHanging) { window.lncHanging(); window.lncHanging = null; }
  if (window.lncUnframe) { window.lncUnframe(); window.lncUnframe = null; }
  var b = null;
  if (document.querySelector('[data-lnc]')) {  // sellado: el elemento de la línea, o ninguno (línea vacía, descartada)
    b = line >= 0 ? document.querySelector('[data-lnc="' + line + '"]') : null;
  } else if (img >= 0) {  // una ilustración: la n.º img del capítulo
    var pics = document.body.querySelectorAll('img, svg');
    b = pics[Math.min(img, pics.length - 1)] || null;
  } else if (t !== null) {
    b = lncFind(t, nth);
  }
  if (!b) return false;
  // Ilustración a página completa (PAGE_JS): su página entera a la vista y el recuadro en el dibujo; centrada, salía
  // medio hueco de arriba con el recuadro como una raya. Con alguna en el capítulo, la vista va por páginas, como el
  // lector: centrar un párrafo dejaba media ilustración debajo
  if (typeof window.lncPages === 'function') window.lncPages();
  var paged = !!document.querySelector('.pagina-completa');
  var whole = b.classList && b.classList.contains('pagina-completa') ? b : null;
  if (whole) b = whole.querySelector('svg') || whole;
  // un párrafo, a 1 px: a 3, sin margen entre párrafos, la raya subrayaba el renglón de antes
  var pic = /^(img|svg)$/i.test(b.tagName) ? b : b.textContent.trim() ? null : b.querySelector('img, svg');
  if (pic) window.lncUnframe = window.lncFramed(pic, color);
  else { b.style.outline = '2px solid ' + color; b.style.outlineOffset = '1px'; }
  window.lncMarked = b;
  // Sangría francesa (índices: text-indent negativo): la primera línea sale por la izquierda de su caja y el recuadro
  // la cortaba. La caja crece lo que sale, sin mover el texto; en las unidades del libro, que siguen al ancho
  var look = b.computedStyleMap(), hang = String(look.get('text-indent')), left = String(look.get('margin-left'));
  if (hang.charAt(0) === '-' && left !== 'auto') {
    var was = ['margin-left', 'padding-left'].map(function (p) {
      return [p, b.style.getPropertyValue(p), b.style.getPropertyPriority(p)];
    });
    var pad = String(look.get('padding-left'));
    b.style.setProperty('margin-left', 'calc(' + left + ' + ' + hang + ')', 'important');
    b.style.setProperty('padding-left', 'calc(' + pad + ' - ' + hang + ')', 'important');
    window.lncHanging = function () { was.forEach(function (p) { b.style.setProperty(p[0], p[1], p[2]); }); };
  }
  if (!reveal)
    return true;
  if (window.lncPaged)
    window.lncTo(window.lncPageOf(whole || b) * window.innerHeight);
  else if (whole)
    window.scrollTo(0, whole.getBoundingClientRect().top + window.scrollY + (parseFloat(whole.style.paddingTop) || 0));
  else if (paged)
    window.scrollTo(0, Math.floor((b.getBoundingClientRect().top + window.scrollY) / window.innerHeight) * window.innerHeight);
  else
    b.scrollIntoView({block: 'center'});
  return true;
})(%s, %s, %s, %s, %s, %s, %s)
"""
# Cada párrafo de la vista del EPUB con el n.º de su párrafo en la hoja (data-lnc-b), buscado como en FIND_JS pero de
# una vez: items [[n.º, letras, n.º de los que también las tienen, línea sellada o -1]]. Así lo escrito se pone al momento (PATCH_JS)
TAG_JS = """
(function (items) {
  if (!document.body) return false;  // a medio cargar
  var sel = 'p, h1, h2, h3, h4, h5, h6, li, blockquote, figcaption, div, td, th';
  var all = Array.prototype.slice.call(document.body.querySelectorAll(sel));
  var letters = all.map(function (e) { return e.textContent.toLowerCase().replace(/[^\\p{L}]+/gu, ''); });
  var bare = all.map(function (e) { return !!e.textContent.trim() && !e.querySelector('img, svg'); });
  document.querySelectorAll('[data-lnc-b]').forEach(function (e) { e.removeAttribute('data-lnc-b'); });
  items.forEach(function (it) {
    if (it[3] >= 0) {  // sellado (convert._stamp): el de su línea
      var own = document.querySelector('[data-lnc="' + it[3] + '"]');
      if (own && !own.hasAttribute('data-lnc-b')) own.setAttribute('data-lnc-b', it[0]);
      return;
    }
    // mismo criterio que FIND_JS: el elemento más interno que contiene el texto (evita fallos con <div> anidados)
    var t = it[1], found = [];
    for (var i = 0; i < all.length; i++)
      if (t ? letters[i].indexOf(t) >= 0 : !letters[i] && bare[i]) found.push(all[i]);
    found = found.filter(function (e) { return !found.some(function (o) { return o !== e && e.contains(o); }); });
    var pick = found[Math.min(it[2], found.length - 1)] || null;
    if (pick && !pick.hasAttribute('data-lnc-b')) pick.setAttribute('data-lnc-b', it[0]);
  });
  return true;
})(%s)
"""
PATCH_JS = """
(function (n, html) {
  var e = document.querySelector('[data-lnc-b="' + n + '"]');
  if (!e) return false;
  try { e.innerHTML = html; } catch (err) { e.textContent = html.replace(/<[^>]*>/g, ''); }
  return true;
})(%s, %s)
"""
# Elementos del cuerpo que se salen a lo ancho de la pantalla del lector: contorno rojo discontinuo (solo en la vista,
# nunca se guarda en el EPUB) y cuenta de los más exteriores (una tabla ancha cuenta como 1, no tabla + filas + celdas)
OVERFLOW_JS = """
(function (color) {
  if (!document.body) return 0;
  var style = document.getElementById('lnc-overflow-style');
  if (!style) {
    style = document.createElement('style');
    style.id = 'lnc-overflow-style';
    (document.head || document.documentElement).appendChild(style);
  }
  style.textContent = '[data-lnc-overflow]{outline:2px dashed ' + color + ' !important;outline-offset:-2px;}';
  document.querySelectorAll('[data-lnc-overflow]').forEach(function (e) {
    e.removeAttribute('data-lnc-overflow');
  });
  var limit = document.documentElement.clientWidth;
  if (!limit) return 0;
  var sx = window.scrollX || 0;
  var skip = {STYLE: 1, SCRIPT: 1, NOSCRIPT: 1, BR: 1, WBR: 1, COL: 1, COLGROUP: 1, SOURCE: 1, TRACK: 1};
  var TEXT_BOXES = {P: 1, H1: 1, H2: 1, H3: 1, H4: 1, H5: 1, H6: 1, LI: 1, DD: 1, DT: 1, FIGCAPTION: 1};
  var all = document.body.querySelectorAll('*');
  var hits = [];
  for (var i = 0; i < all.length; i++) {
    var e = all[i];
    var tag = (e.tagName || '').toUpperCase();
    // la ilustración a página completa llena el ancho a propósito (paginada, al cargar aún no está en su columna)
    if (skip[tag] || (e.closest && e.closest('#lnc-note, .pagina-completa'))) continue;
    var r = e.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) continue;
    // paginada, cada trozo contra su columna: un elemento partido entre páginas (el <body>) mide todas juntas
    var parts = window.lncPaged ? e.getClientRects() : [r], wide = false;
    for (var k = 0; k < parts.length; k++) {
      var col = window.lncPaged ? Math.floor((parts[k].left + sx + 1) / window.innerWidth) * window.innerWidth : 0;
      if (parts[k].right + sx - col > limit + 1) wide = true;
    }
    if (!wide && e.clientWidth > 0 && e.scrollWidth > e.clientWidth + 1) {
      var cs = getComputedStyle(e);
      var ov = cs.overflowX || cs.overflow || 'visible';
      // Un párrafo con una palabra o URL más ancha que el lector se sale aunque su caja quepa; en una sección
      // el ancho de dentro es el de sus hijos, que ya se miran. Un separador (p.brk o el de faithful, centrado
      // con nowrap y overflow: hidden) se recorta a 1 línea a propósito
      var isSep = tag === 'P' && ov === 'hidden' && (e.classList.contains('brk')
          || (cs.whiteSpace === 'nowrap' && cs.textAlign === 'center'));
      if ((ov !== 'visible' || tag === 'PRE' || TEXT_BOXES[tag]) && !isSep) wide = true;
    }
    if (wide) hits.push(e);
  }
  var top = hits.filter(function (e) {
    return !hits.some(function (o) { return o !== e && o.contains(e); });
  });
  for (var j = 0; j < top.length; j++) top[j].setAttribute('data-lnc-overflow', String(j));
  window.lncOverflows = top;
  return top.length;
})(%s)
"""
GOTO_OVERFLOW_JS = """
(function (i) {
  var el = (window.lncOverflows && window.lncOverflows[i])
           || document.querySelector('[data-lnc-overflow="' + i + '"]')
           || document.querySelector('[data-lnc-overflow]');
  if (!el) return false;
  if (window.lncPaged) window.lncTo(window.lncPageOf(el) * window.innerHeight);
  else el.scrollIntoView({block: 'center', inline: 'nearest'});
  return true;
})(%s)
"""
# Modo oscuro de lector: fondo oscuro y letra clara; ilustraciones, recuadros, tablas diseñadas, resaltados y colores de letra, tal cual
HEADING_COLORS_JS = r"""
document.querySelectorAll('h1,h2,h3,h4,h5,h6,h1 *,h2 *,h3 *,h4 *,h5 *,h6 *').forEach(function(el) {
  const style = getComputedStyle(el);
  const rgb = style.color.match(/^rgba?\((\d+),\s*(\d+),\s*(\d+)/);
  if (rgb && (Math.max(...rgb.slice(1)) - Math.min(...rgb.slice(1)) > 8 ||
              style.backgroundColor !== 'rgba(0, 0, 0, 0)')) {
    el.setAttribute('data-lnc-heading-color', '');
  }
});
"""

DARK = """
html, body { background: #1a1a1a !important; color: #ececec !important; }
body *:not([data-lnc-heading-color]):not(img):not(svg):not(image):not(.marco):not(.marco *):not(.brk):not(.brk *):not(.lnc-sep-color):not(.lnc-sep-color *):not(table.lnc-word):not(table.lnc-word *):not(table.tabla.juego):not(table.tabla.juego *):not(table.tabla[style]):not(table.tabla[style] *):not(table.tabla td[style*="background-color"]):not(table.tabla th[style*="background-color"]):not(table.tabla td[style*="background-color"] *):not(table.tabla th[style*="background-color"] *):not(table.tabla td[style*="border-color"]):not(table.tabla th[style*="border-color"]):not(mark):not(mark *):not(span[style*="background"]):not(span[style*="background"] *):not(span[style*="color"]):not(span[style*="color"] *) {
  color: inherit !important; background-color: transparent !important; border-color: #555555 !important; }
table.lnc-word { color: #1a1a1a; }
mark, span[style*="background-color"]:not([style*="background-color: transparent"]):not([style*="; color"]):not([style*=";color"]):not([style^="color"]) { color: #1a1a1a !important; }
a { color: #8fb4ff !important; }
"""

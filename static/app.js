'use strict';
/* GeoFotos: interfaz. Mapa (Leaflet + markercluster) a la izquierda, lista a la derecha.
   El arrastre entre lista, mapa y mosaico es propio (pointer events), no el de Leaflet. */

const TOKEN = document.querySelector('meta[name=geofotos-token]').content;
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const LS = {
  get(k, d) { try { const v = localStorage.getItem('gf.' + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { localStorage.setItem('gf.' + k, JSON.stringify(v)); },
};
const sleep = ms => new Promise(r => setTimeout(r, ms));
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/* ------------------------------------------------------------------ iconos */
const ICONS = {
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  refresh: '<path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/>',
  history: '<path d="M3 12a9 9 0 1 0 2.6-6.4L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l3 2"/>',
  lock: '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
  unlock: '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 7.6-1.7"/>',
  pin: '<path d="M12 21s-7-6.2-7-11a7 7 0 0 1 14 0c0 4.8-7 11-7 11z"/><circle cx="12" cy="10" r="2.5"/>',
  pinoff: '<path d="M12 21s-7-6.2-7-11a7 7 0 0 1 1-3.6M9 3.7A7 7 0 0 1 19 10c0 2-1.2 4.3-2.6 6.3"/><path d="M3 3l18 18"/>',
  fit: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/><circle cx="12" cy="12" r="2"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  left: '<path d="M15 5l-7 7 7 7"/>',
  right: '<path d="M9 5l7 7-7 7"/>',
  up: '<path d="M12 19V5M5 12l7-7 7 7"/>',
  play: '<path d="M7 4.5v15l12.5-7.5z"/>',
  server: '<rect x="3" y="4" width="18" height="7" rx="1.5"/><rect x="3" y="13" width="18" height="7" rx="1.5"/><path d="M7 7.5h.01M7 16.5h.01"/>',
  home: '<path d="M3 11l9-7 9 7"/><path d="M5 10v10h14V10"/>',
  image: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="M21 17l-5-5-9 8"/>',
  undo: '<path d="M9 14L4 9l5-5"/><path d="M4 9h11a5 5 0 0 1 0 10h-3"/>',
  zoom: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5M11 8v6M8 11h6"/>',
  list: '<path d="M9 6h12M9 12h12M9 18h12"/><path d="M4 6h.01M4 12h.01M4 18h.01"/>',
  trash: '<path d="M4 7h16M9 7V4.5h6V7M6.5 7l.8 12.2A2 2 0 0 0 9.3 21h5.4a2 2 0 0 0 2-1.8L17.5 7M10 11v6M14 11v6"/>',
  grid: '<rect x="3.5" y="3.5" width="7" height="7" rx="1.5"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.5"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.5"/><rect x="13.5" y="13.5" width="7" height="7" rx="1.5"/>',
};
const svg = n => `<svg class="ic" viewBox="0 0 24 24" ${n === 'play' ? 'fill="currentColor" stroke="none"' : 'fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"'} aria-hidden="true">${ICONS[n] || ''}</svg>`;
function hydrateIcons(root = document) { for (const el of $$('i[data-i]', root)) if (!el.firstChild) el.innerHTML = svg(el.dataset.i); }
hydrateIcons();
// Miniatura imposible (formato raro, fichero dañado): hueco limpio en vez de icono roto.
document.addEventListener('error', e => { if (e.target.tagName === 'IMG') e.target.classList.add('noimg'); }, true);

/* --------------------------------------------------------------------- API */
async function api(path, { method = 'GET', body } = {}) {
  const r = await fetch(path, {
    method, body: body ? JSON.stringify(body) : undefined,
    headers: { 'X-Token': TOKEN, ...(body ? { 'Content-Type': 'application/json' } : {}) },
  });
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`;
    try { const j = await r.json(); msg = Array.isArray(j.detail) ? j.detail.map(d => d.msg).join('; ') : (j.detail || msg); } catch { /* texto plano */ }
    throw new Error(msg);
  }
  return r.json();
}
// big: miniatura de 640 px para el mosaico grande de la lista (la normal es de 256).
const thumbUrl = (it, big = false) => `/api/thumb/${it.id}?t=${TOKEN}&v=${Math.round(it.mtime || 0)}${big ? '&s=m' : ''}`;
const viewUrl = it => `/api/view/${it.id}?t=${TOKEN}&v=${it.size}`;

/* ------------------------------------------------------------------ estado */
const S = {
  items: [], byId: new Map(), dir: null, uri: null, recursive: false,
  sort: LS.get('sort', 'date-asc'), hideLocated: LS.get('hideLocated', false), filter: '',
  selected: new Set(), anchor: null, visible: [], rows: new Map(),
  locked: LS.get('locked', false), saving: new Set(), undo: [],
  view: LS.get('listView', 'list'), size: { list: LS.get('listThumb', 56), grid: LS.get('gridThumb', 120) },
};
// Tamaño de miniatura (px CSS) por vista: lado de la miniatura en la lista, ancho mínimo de la celda en el mosaico.
const SIZE_RANGE = { list: [40, 160], grid: [64, 360] };

/* --------------------------------------------------------------- formatos */
function fmtDate(d) {
  if (!d) return 'Sin fecha';
  const m = /^(\d{4}):(\d{2}):(\d{2})[ T](\d{2}):(\d{2})/.exec(d);
  return m ? `${m[3]}/${m[2]}/${m[1]} ${m[4]}:${m[5]}` : d;
}
const fmtLL = (lat, lon) => `${lat.toFixed(5)}, ${lon.toFixed(5)}`;
function fmtDur(s) { if (!s && s !== 0) return ''; s = Math.round(s); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; }
const fmtCount = n => n >= 1000 ? (n / 1000).toFixed(n >= 10000 ? 0 : 1).replace('.', ',') + 'k' : String(n);
const plural = (n, a, b) => `${n} ${n === 1 ? a : b}`;

/* -------------------------------------------------------------------- mapa */
const map = L.map('map', { zoomControl: false, worldCopyJump: true, maxZoom: 21 });
L.control.zoom({ position: 'topleft', zoomInTitle: 'Acercar', zoomOutTitle: 'Alejar' }).addTo(map);
L.control.scale({ imperial: false, position: 'bottomleft' }).addTo(map);
const T = (url, o) => L.tileLayer(url, { maxZoom: 21, ...o });
const IGN = (svc, layer, fmt) => `https://www.ign.es/wmts/${svc}?service=WMTS&request=GetTile&version=1.0.0&Format=image/${fmt}&layer=${layer}&style=default&tilematrixset=GoogleMapsCompatible&TileMatrix={z}&TileRow={y}&TileCol={x}`;
const OSM_ATT = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>';
const BASES = {
  'OpenStreetMap': T('https://tile.openstreetmap.org/{z}/{x}/{y}.png', { maxNativeZoom: 19, attribution: OSM_ATT }),
  'Satélite (Esri)': T('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', { maxNativeZoom: 19, attribution: 'Imágenes &copy; Esri, Maxar, Earthstar Geographics' }),
  'Ortofoto PNOA (España)': T(IGN('pnoa-ma', 'OI.OrthoimageCoverage', 'jpeg'), { maxNativeZoom: 20, attribution: 'PNOA &copy; <a href="https://www.ign.es">IGN</a>' }),
  'Mapa IGN (España)': T(IGN('ign-base', 'IGNBaseTodo', 'png'), { maxNativeZoom: 17, attribution: '&copy; <a href="https://www.ign.es">IGN</a>' }),
  'Topográfico (OpenTopoMap)': T('https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png', { maxNativeZoom: 17, subdomains: 'abc', attribution: `${OSM_ATT}, SRTM | &copy; OpenTopoMap (CC-BY-SA)` }),
  'Claro (CARTO)': T('https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png', { maxNativeZoom: 20, subdomains: 'abcd', attribution: `${OSM_ATT} &copy; CARTO` }),
  'Oscuro (CARTO)': T('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png', { maxNativeZoom: 20, subdomains: 'abcd', attribution: `${OSM_ATT} &copy; CARTO` }),
};
const OVERLAYS = {
  'Nombres y fronteras': T('https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}', { maxNativeZoom: 19, attribution: 'Esri' }),
};
(BASES[LS.get('base', 'OpenStreetMap')] || BASES.OpenStreetMap).addTo(map);
for (const n of LS.get('overlays', [])) OVERLAYS[n]?.addTo(map);
L.control.layers(BASES, OVERLAYS, { position: 'topright' }).addTo(map);
map.on('baselayerchange', e => LS.set('base', e.name));
map.on('overlayadd overlayremove', () => LS.set('overlays', Object.keys(OVERLAYS).filter(n => map.hasLayer(OVERLAYS[n]))));
const v0 = LS.get('view', { lat: 40.2, lng: -3.7, z: 6 });
map.setView([v0.lat, v0.lng], v0.z);
map.on('moveend', () => { const c = map.getCenter(); LS.set('view', { lat: c.lat, lng: c.lng, z: map.getZoom() }); });
const coordsEl = $('#coords');
map.on('mousemove', e => { coordsEl.textContent = fmtLL(e.latlng.lat, e.latlng.wrap().lng); });
map.on('mouseout', () => { if (!P?.active) coordsEl.textContent = ''; });

const MapButtons = L.Control.extend({
  options: { position: 'topleft' },
  onAdd() {
    const bar = L.DomUtil.create('div', 'leaflet-bar');
    const mk = (title, fn) => {
      const a = L.DomUtil.create('a', 'gf-ctl', bar);
      a.href = '#'; a.title = title; a.setAttribute('role', 'button');
      L.DomEvent.on(a, 'click', e => { L.DomEvent.preventDefault(e); fn(); });
      return a;
    };
    mk('Encuadrar todas las fotos con ubicación', fitAll).innerHTML = svg('fit');
    this.lock = mk('', toggleLock);
    L.DomEvent.disableClickPropagation(bar);
    return bar;
  },
});
const buttons = new MapButtons().addTo(map);
function paintLock() {
  const a = buttons.lock;
  a.innerHTML = svg(S.locked ? 'lock' : 'unlock');
  a.classList.toggle('on', S.locked);
  a.title = S.locked ? 'Edición en el mapa bloqueada: arrastrar mueve el mapa. Clic para permitir mover fotos.'
    : 'Se pueden arrastrar fotos y grupos del mapa. Clic para bloquear.';
  document.body.classList.toggle('locked', S.locked);
}
function toggleLock() { S.locked = !S.locked; LS.set('locked', S.locked); paintLock(); }
paintLock();

/* Marcadores: una miniatura por foto; los grupos muestran la más antigua y el número. */
const mcg = L.markerClusterGroup({
  maxClusterRadius: 64, spiderfyOnMaxZoom: false, zoomToBoundsOnClick: false, showCoverageOnHover: false,
  chunkedLoading: true, removeOutsideVisibleBounds: true, iconCreateFunction: clusterIcon,
});
map.addLayer(mcg);
const markers = new Map();
const ICON_SIZE = [52, 59], ICON_ANCHOR = [26, 59];
const PhotoIcon = L.DivIcon.extend({
  createIcon(old) {
    const el = L.DivIcon.prototype.createIcon.call(this, old);
    const id = this.options.itemId;
    el.dataset.id = id;
    el.classList.toggle('sel', S.selected.has(id));
    el.classList.toggle('saving', S.saving.has(id));
    return el;
  },
});
function photoIcon(it) {
  return new PhotoIcon({
    itemId: it.id, className: 'pm', iconSize: ICON_SIZE, iconAnchor: ICON_ANCHOR,
    html: `<div class="box"><img src="${thumbUrl(it)}" alt="">${it.kind === 'video' ? `<span class="vid">${svg('play')}</span>` : ''}</div><div class="tip"></div>`,
  });
}
function clusterIcon(c) {
  const kids = c.getAllChildMarkers();
  let rep = null, sel = false;
  for (const m of kids) {
    const it = S.byId.get(m.itemId);
    if (!it) continue;
    if (S.selected.has(it.id)) sel = true;
    if (!rep || (it.date || '~') < (rep.date || '~')) rep = it;
  }
  return L.divIcon({
    className: 'pc' + (sel ? ' sel' : ''), iconSize: ICON_SIZE, iconAnchor: ICON_ANCHOR,
    html: `<div class="box">${rep ? `<img src="${thumbUrl(rep)}" alt="">` : ''}</div><div class="tip"></div><div class="count">${fmtCount(kids.length)}</div>`,
  });
}
function syncMarkers(ids) {
  const add = [], rem = [];
  for (const id of ids) {
    const old = markers.get(id);
    if (old) { rem.push(old); markers.delete(id); }
    const it = S.byId.get(id);
    if (it && it.lat != null) {
      const m = L.marker([it.lat, it.lon], { icon: photoIcon(it), keyboard: false });
      m.itemId = id;
      markers.set(id, m);
      add.push(m);
    }
  }
  if (rem.length) mcg.removeLayers(rem);
  if (add.length) mcg.addLayers(add);
}
function rebuildMarkers() { mcg.clearLayers(); markers.clear(); syncMarkers(S.items.map(i => i.id)); }
function layerOfIcon(el) {
  let found = null;
  mcg._featureGroup.eachLayer(l => { if (l._icon === el) found = l; });
  return found;
}
function locatedBounds() {
  const pts = S.items.filter(i => i.lat != null).map(i => [i.lat, i.lon]);
  return pts.length ? L.latLngBounds(pts) : null;
}
function fitAll() {
  const b = locatedBounds();
  if (b) map.fitBounds(b, { padding: [50, 50], maxZoom: 16 });
  else toast('Ninguna foto de esta carpeta tiene ubicación todavía');
}
function pulseAt(lat, lon) {
  const m = L.marker([lat, lon], {
    interactive: false, keyboard: false, zIndexOffset: -1000,
    icon: L.divIcon({ className: '', html: '<div class="pulse"></div>', iconSize: [60, 60], iconAnchor: [30, 30] }),
  }).addTo(map);
  setTimeout(() => m.remove(), 3700);
}
function focusOnMap(it) {
  if (!it || it.lat == null) return;
  map.setView([it.lat, it.lon], Math.max(map.getZoom(), 16));
  pulseAt(it.lat, it.lon);
}

/* Mosaico al hacer clic en un grupo */
let mosaicPopup = null;
function openMosaic(cluster) {
  const its = cluster.getAllChildMarkers().map(m => S.byId.get(m.itemId)).filter(Boolean).sort(SORTS['date-asc']);
  const ids = its.map(i => i.id);
  const html = `<div class="mosaic"><div class="mh"><b>${plural(its.length, 'elemento', 'elementos')}</b><span class="spacer"></span>
    <button class="btn" data-act="zoom">${svg('zoom')}Acercar</button></div>
    <div class="mg">${its.map(it => `<div class="mt${S.selected.has(it.id) ? ' sel' : ''}" data-id="${it.id}" title="${esc(it.name)} · ${fmtDate(it.date)}"><img loading="lazy" src="${thumbUrl(it)}" alt=""></div>`).join('')}</div>
    <div class="hint2">Clic: pantalla completa · Arrastrar: a otro sitio del mapa, o a la lista para quitar la ubicación</div></div>`;
  mosaicPopup = L.popup({ className: 'mosaic-popup', maxWidth: 480, minWidth: 220, offset: L.point(0, -50), autoPanPadding: L.point(30, 30) })
    .setLatLng(cluster.getLatLng()).setContent(html).openOn(map);
  mosaicPopup.ids = ids;
  const el = mosaicPopup.getElement();
  el.querySelector('[data-act=zoom]').addEventListener('click', () => {
    const b = cluster.getBounds();
    map.closePopup();
    map.fitBounds(b, { padding: [60, 60], maxZoom: 19 });
  });
}

/* -------------------------------------------------------------------- lista */
const coll = new Intl.Collator('es', { numeric: true, sensitivity: 'base' });
const byName = (a, b) => coll.compare(a.name, b.name);
const byDate = dir => (a, b) => {
  if (!a.date || !b.date) return (a.date ? -1 : b.date ? 1 : 0) || byName(a, b);
  return (a.date < b.date ? -dir : a.date > b.date ? dir : 0) || byName(a, b);
};
const SORTS = {
  'date-asc': byDate(1), 'date-desc': byDate(-1), 'name-asc': byName, 'name-desc': (a, b) => byName(b, a),
  'size-desc': (a, b) => b.size - a.size || byName(a, b),
  type: (a, b) => a.kind.localeCompare(b.kind) || a.ext.localeCompare(b.ext) || byDate(1)(a, b),
  folder: (a, b) => coll.compare(a.rel || '', b.rel || '') || byDate(1)(a, b),
};
const listEl = $('#list');

function computeVisible() {
  const f = S.filter.trim().toLowerCase();
  return S.items.filter(it => (!S.hideLocated || it.lat == null)
    && (!f || it.name.toLowerCase().includes(f) || (it.rel || '').toLowerCase().includes(f)))
    .sort(SORTS[S.sort] || SORTS['date-asc']);
}
// ¿Hace falta la miniatura grande? La normal (256 px, o 160 px si es la EXIF de un remoto)
// recortada a cuadrado se queda en ~120–190 px reales.
const bigThumbs = () => S.size[S.view] * (window.devicePixelRatio || 1) > 150;
function fillRow(el, it) {
  const has = it.lat != null;
  el.className = 'it' + (S.selected.has(it.id) ? ' sel' : '') + (S.saving.has(it.id) ? ' saving' : '');
  const pinTitle = !it.writable ? 'Formato sin soporte para escribir la ubicación'
    : has ? `Ubicada: ${fmtLL(it.lat, it.lon)}` : 'Sin ubicación: arrástrala al mapa';
  const img = `<img loading="lazy" draggable="false" src="${thumbUrl(it, bigThumbs())}" alt="">`;
  const vid = it.kind === 'video' ? `<span class="badge">${svg('play')}${fmtDur(it.duration)}</span>` : '';
  const pin = attrs => `<div class="pin${has ? ' on' : ''}${it.writable ? '' : ' ro'}"${attrs}>${svg(!it.writable ? 'lock' : has ? 'pin' : 'pinoff')}</div>`;
  if (S.view === 'grid') {
    el.title = `${it.name}\n${fmtDate(it.date)}${S.recursive && it.rel && it.rel !== '.' ? `\n${it.rel}` : ''}\n${pinTitle}`;
    el.innerHTML = `${img}${vid}${pin('')}<div class="cap"><div class="nm">${esc(it.name)}</div><div class="dt">${fmtDate(it.date)}</div></div>`;
    return;
  }
  el.removeAttribute('title');
  el.innerHTML = `<div class="th">${img}${vid}</div>
    <div class="meta"><div class="nm" title="${esc(it.name)}">${esc(it.name)}</div>
    <div class="dt${it.date_src === 'file' ? ' file' : ''}" title="${it.date_src === 'file' ? 'Sin fecha de captura: fecha del fichero' : 'Fecha de captura'}">${fmtDate(it.date)}</div>
    ${S.recursive && it.rel && it.rel !== '.' ? `<div class="sub">${esc(it.rel)}</div>` : ''}</div>
    ${pin(` title="${esc(pinTitle)}"`)}`;
}
function renderList() {
  const top = listEl.scrollTop;
  paintView();
  S.visible = computeVisible();
  S.rows.clear();
  const frag = document.createDocumentFragment();
  for (const it of S.visible) {
    const el = document.createElement('div');
    el.dataset.id = it.id;
    fillRow(el, it);
    S.rows.set(it.id, el);
    frag.appendChild(el);
  }
  listEl.replaceChildren(frag);
  listEl.scrollTop = top;
  renderStats();
  const empty = $('#listEmpty');
  if (!S.dir) { empty.hidden = false; empty.innerHTML = 'Abre una carpeta para empezar.<br><small>También carpetas remotas (SSH, SMB, WebDAV…)</small>'; }
  else if (!S.items.length) { empty.hidden = false; empty.textContent = 'No hay fotos ni vídeos en esta carpeta.'; }
  else if (!S.visible.length) { empty.hidden = false; empty.textContent = S.hideLocated ? '¡Todas tienen ubicación!' : 'Nada coincide con el filtro.'; }
  else empty.hidden = true;
}
function renderStats() {
  const n = S.items.length, loc = S.items.filter(i => i.lat != null).length;
  const hidden = n - S.visible.length;
  $('#stats').innerHTML = !S.dir ? '' : `<span><b>${n}</b> elementos</span><span class="loc">${loc} con ubicación</span><span class="noloc">${n - loc} sin ubicación</span>`
    + (hidden ? `<span>${hidden} ocultos</span>` : '')
    + (S.selected.size ? `<span><b>${S.selected.size}</b> seleccionados</span><button type="button" class="btn danger" id="btnDelSel" title="Borrar las seleccionadas (Supr)">${svg('trash')}Borrar</button>` : '');
}
$('#stats').addEventListener('click', e => { if (e.target.closest('#btnDelSel')) deleteItems([...S.selected]); });
let prevSel = new Set();
function applySelection() {
  for (const [id, el] of S.rows) el.classList.toggle('sel', S.selected.has(id));
  for (const el of $$('.pm[data-id]', map.getPane('markerPane'))) el.classList.toggle('sel', S.selected.has(el.dataset.id));
  const changed = [];
  for (const id of new Set([...prevSel, ...S.selected])) if (prevSel.has(id) !== S.selected.has(id) && markers.has(id)) changed.push(markers.get(id));
  if (changed.length) mcg.refreshClusters(changed);
  prevSel = new Set(S.selected);
  renderStats();
}
function selectRow(id, e) {
  if (e.shiftKey && S.anchor && S.rows.has(S.anchor)) {
    const ids = S.visible.map(i => i.id);
    const [a, b] = [ids.indexOf(S.anchor), ids.indexOf(id)].sort((x, y) => x - y);
    if (!(e.ctrlKey || e.metaKey)) S.selected.clear();
    for (const x of ids.slice(a, b + 1)) S.selected.add(x);
  } else if (e.ctrlKey || e.metaKey) {
    S.selected.has(id) ? S.selected.delete(id) : S.selected.add(id);
    S.anchor = id;
  } else {
    S.selected = new Set([id]);
    S.anchor = id;
    focusOnMap(S.byId.get(id));
  }
  applySelection();
}
function moveSelection(delta) {
  if (!S.visible.length) return;
  const ids = S.visible.map(i => i.id);
  let i = S.anchor ? ids.indexOf(S.anchor) : -1;
  i = i < 0 ? 0 : Math.max(0, Math.min(ids.length - 1, i + delta));
  S.selected = new Set([ids[i]]);
  S.anchor = ids[i];
  applySelection();
  S.rows.get(ids[i])?.scrollIntoView({ block: 'nearest' });
  const it = S.byId.get(ids[i]);
  if (!it) return;
  if (it.lat != null) map.panTo([it.lat, it.lon]);
}
listEl.addEventListener('dblclick', e => {
  const row = e.target.closest('.it');
  if (!row) return;
  const ids = S.visible.map(i => i.id);
  openViewer(ids, ids.indexOf(row.dataset.id));
});

$('#sort').value = S.sort;
$('#sort').addEventListener('change', e => { S.sort = e.target.value; LS.set('sort', S.sort); renderList(); });
$('#hideLocated').checked = S.hideLocated;
$('#hideLocated').addEventListener('change', e => { S.hideLocated = e.target.checked; LS.set('hideLocated', S.hideLocated); renderList(); });

/* Vista de lista o mosaico, y tamaño de las miniaturas */
const sizeInput = $('#thumbSize');
function gridColumns() {
  if (S.view !== 'grid') return 1;
  return getComputedStyle(listEl).gridTemplateColumns.split(' ').filter(Boolean).length || 1;
}
function paintView() {
  const v = S.view, [lo, hi] = SIZE_RANGE[v];
  listEl.classList.toggle('grid', v === 'grid');
  listEl.style.setProperty('--sz', S.size[v] + 'px');
  listEl.classList.toggle('caps', v === 'grid' && S.size.grid >= 140);
  $('#viewList').setAttribute('aria-pressed', v === 'list');
  $('#viewGrid').setAttribute('aria-pressed', v === 'grid');
  sizeInput.min = lo; sizeInput.max = hi; sizeInput.value = S.size[v];
  fitRows();
}
// Filas del mosaico tan altas como anchas son las columnas: celdas cuadradas.
function fitRows() {
  if (S.view !== 'grid') return;
  const w = parseFloat(getComputedStyle(listEl).gridTemplateColumns);
  if (w > 0) listEl.style.setProperty('--row', w + 'px');
}
new ResizeObserver(fitRows).observe(listEl);
// Elemento de referencia para que no salte el scroll al cambiar vista o tamaño:
// el seleccionado si se ve; si no, el primero visible.
function scrollRef() {
  const r = listEl.getBoundingClientRect();
  const a = S.anchor && S.rows.get(S.anchor);
  if (a) { const b = a.getBoundingClientRect(); if (b.bottom > r.top && b.top < r.bottom) return { el: a, off: b.top - r.top }; }
  const el = document.elementFromPoint(r.left + 14, r.top + 10)?.closest('#list .it');
  return el ? { el, off: el.getBoundingClientRect().top - r.top } : null;
}
function restoreScroll(ref) {
  if (!ref?.el.isConnected) return;
  listEl.scrollTop += ref.el.getBoundingClientRect().top - listEl.getBoundingClientRect().top - ref.off;
}
function setView(v) {
  if (v === S.view) return;
  const ref = scrollRef();
  S.view = v; LS.set('listView', v);
  renderList();
  if (ref) { const el = S.rows.get(ref.el.dataset.id); if (el) { ref.el = el; restoreScroll(ref); } }
}
function setSize(px) {
  const [lo, hi] = SIZE_RANGE[S.view];
  px = Math.round(Math.max(lo, Math.min(hi, px)));
  if (px === S.size[S.view]) return;
  const ref = scrollRef(), wasBig = bigThumbs();
  S.size[S.view] = px;
  LS.set(S.view === 'grid' ? 'gridThumb' : 'listThumb', px);
  paintView();
  // Al pasar el umbral se cambian las imágenes por las de otra resolución.
  if (bigThumbs() !== wasBig) for (const img of $$('img', listEl)) {
    const it = S.byId.get(img.closest('.it')?.dataset.id);
    if (it) img.src = thumbUrl(it, !wasBig);
  }
  restoreScroll(ref);
}
$('#viewList').addEventListener('click', () => setView('list'));
$('#viewGrid').addEventListener('click', () => setView('grid'));
sizeInput.addEventListener('input', () => setSize(+sizeInput.value));
listEl.addEventListener('wheel', e => {
  if (!(e.ctrlKey || e.metaKey)) return;
  e.preventDefault();
  setSize(S.size[S.view] * (e.deltaY < 0 ? 1.12 : 1 / 1.12));
}, { passive: false });

let filterTimer;
$('#filter').addEventListener('input', e => { clearTimeout(filterTimer); filterTimer = setTimeout(() => { S.filter = e.target.value; renderList(); }, 150); });

/* ------------------------------------------------------- abrir una carpeta */
function setItems(r, recursive) {
  S.items = r.items;
  S.byId = new Map(r.items.map(i => [i.id, i]));
  S.dir = r.path; S.uri = r.uri; S.recursive = recursive;
  S.selected.clear(); prevSel.clear(); S.anchor = null;
  const label = $('#dirLabel');
  label.textContent = '\u200e' + (r.uri || r.path) + (recursive ? '  (+ subcarpetas)' : '') + '\u200e';
  label.title = r.uri ? `${r.uri}\n${r.path}` : r.path;
  map.closePopup();
  rebuildMarkers();
  listEl.scrollTop = 0;
  renderList();
  const b = locatedBounds();
  if (b) map.fitBounds(b, { padding: [50, 50], maxZoom: 16 });
  LS.set('last', { path: r.path, recursive });
  const rec = LS.get('recent', []).filter(x => x.path !== r.path);
  rec.unshift({ path: r.path, recursive, label: r.uri || r.path });
  LS.set('recent', rec.slice(0, 8));
}
async function openDir(path, recursive = false) {
  const ov = $('#scanOverlay'), txt = $('#scanText');
  ov.hidden = false; txt.textContent = 'Buscando fotos y vídeos…';
  try {
    const { id } = await api('/api/scan', { method: 'POST', body: { path, recursive } });
    for (;;) {
      await sleep(300);
      const s = await api(`/api/scan/${id}`);
      if (s.finished) {
        if (s.error) throw new Error(s.error);
        setItems(s, recursive);
        break;
      }
      txt.textContent = s.phase === 'listing' ? `Buscando fotos y vídeos… ${s.listed}` : `Leyendo metadatos ${s.done} / ${s.total}`;
    }
  } catch (err) {
    toast(`No se pudo abrir ${path}: ${err.message}`, { err: true });
  } finally {
    ov.hidden = true;
  }
}
$('#btnReload').addEventListener('click', () => S.dir && openDir(S.dir, S.recursive));

/* Diálogo de apertura */
const dlgOpen = $('#dlgOpen');
let browseCur = null, browseSeq = 0, pathDirty = false;
async function showOpenDialog() {
  dlgOpen.showModal();
  $('#chkRecursive').checked = S.recursive;
  pathDirty = false;
  loadPlaces();
  renderRecent();
  const start = S.dir || LS.get('last', {}).path;
  if (start) { browse(start, true); return; }
  const seq = browseSeq;
  const r = await api('/api/places').catch(() => ({ home: '/' }));
  if (seq === browseSeq && !pathDirty) browse(r.home, true);  // si ya ha navegado o está escribiendo, no pisarle
}
async function loadPlaces() {
  try {
    const r = await api('/api/places');
    $('#places').innerHTML = r.places.map(p => `<button type="button" class="btn" data-path="${esc(p.path)}" title="${esc(p.path)}">${svg(p.icon === 'remote' ? 'server' : p.icon === 'home' ? 'home' : 'image')}<span>${esc(p.name)}</span></button>`).join('');
    for (const b of $$('#places .btn')) b.addEventListener('click', () => browse(b.dataset.path));
  } catch (err) { $('#places').textContent = err.message; }
}
function renderRecent() {
  const rec = LS.get('recent', []);
  $('#recent').innerHTML = rec.length ? 'Recientes: ' + rec.map((r, i) => `<a data-i="${i}" title="${esc(r.path)}">&lrm;${esc(r.label || r.path)}&lrm;</a>`).join('') : '';
  for (const a of $$('#recent a')) a.addEventListener('click', () => {
    const r = rec[+a.dataset.i];
    dlgOpen.close();
    openDir(r.path, r.recursive);
  });
}
async function browse(path, auto = false) {
  const info = $('#dirInfo'), ul = $('#dirList');
  info.textContent = 'Cargando…';
  const my = ++browseSeq;
  try {
    const r = await api('/api/ls?path=' + encodeURIComponent(path));
    if (my !== browseSeq || (auto && pathDirty)) return;  // navegación anterior, o el usuario ya está escribiendo
    browseCur = r.path;
    pathDirty = false;
    $('#pathInput').value = r.path;
    $('#btnUp').disabled = !r.parent;
    $('#btnUp').dataset.path = r.parent || '';
    info.textContent = `${plural(r.media, 'foto o vídeo', 'fotos y vídeos')} en esta carpeta` + (r.remote ? ' · remota' : '') + (r.uri ? ` · ${r.uri}` : '');
    ul.innerHTML = r.dirs.length ? r.dirs.map(d => `<li data-name="${esc(d)}">${svg('folder')}<span>${esc(d)}</span></li>`).join('')
      : '<li class="none">(sin subcarpetas)</li>';
    for (const li of $$('li[data-name]', ul)) li.addEventListener('click', () => browse(r.path.replace(/\/$/, '') + '/' + li.dataset.name));
  } catch (err) {
    if (my === browseSeq) info.textContent = err.message;
  }
}
$('#btnOpen').addEventListener('click', showOpenDialog);
$('#btnUp').addEventListener('click', e => e.currentTarget.dataset.path && browse(e.currentTarget.dataset.path));
$('#btnGo').addEventListener('click', () => browse($('#pathInput').value));
$('#pathInput').addEventListener('input', () => { pathDirty = true; });
$('#pathInput').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); browse(e.target.value); } });
$('#btnCancelOpen').addEventListener('click', () => dlgOpen.close());
$('#btnDoOpen').addEventListener('click', () => {
  if (!browseCur) return;
  dlgOpen.close();
  openDir(browseCur, $('#chkRecursive').checked);
});

/* Conexión a servidores remotos (gio mount, con las preguntas reenviadas aquí) */
let mountJob = null, answerResolve = null;
async function mountUrl() {
  const url = $('#urlInput').value.trim();
  const st = $('#mountStatus');
  if (!url) return;
  st.textContent = 'Conectando…';
  $('#btnMount').disabled = true;
  try {
    let s = await api('/api/mount', { method: 'POST', body: { url } });
    mountJob = s.id;
    for (;;) {
      if (s.state === 'done') {
        st.textContent = `Conectado: ${s.path}`;
        loadPlaces();
        browse(s.path);
        break;
      }
      if (s.state === 'error') { st.textContent = `Error: ${s.error}`; break; }
      if (s.state === 'prompt') {
        const text = await askMount(s.prompt, s.secret);
        if (text === null) { await api(`/api/mount/${s.id}/cancel`, { method: 'POST' }); st.textContent = 'Cancelado'; break; }
        s = await api(`/api/mount/${s.id}/answer`, { method: 'POST', body: { text } });
        continue;
      }
      await sleep(400);
      s = await api(`/api/mount/${s.id}`);
    }
  } catch (err) {
    st.textContent = `Error: ${err.message}`;
  } finally {
    $('#mountPrompt').hidden = true;
    $('#btnMount').disabled = false;
    mountJob = null;
  }
}
function askMount(question, secret) {
  const box = $('#mountPrompt'), inp = $('#mountAnswer');
  $('#mountQuestion').textContent = question;
  inp.type = secret ? 'password' : 'text';
  inp.value = '';
  box.hidden = false;
  inp.focus();
  return new Promise(res => { answerResolve = res; });
}
function answerMount(val) { if (answerResolve) { const r = answerResolve; answerResolve = null; $('#mountPrompt').hidden = true; r(val); } }
$('#btnMount').addEventListener('click', mountUrl);
$('#urlInput').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); mountUrl(); } });
$('#btnAnswer').addEventListener('click', () => answerMount($('#mountAnswer').value));
$('#mountAnswer').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); answerMount(e.target.value); } });
$('#btnMountCancel').addEventListener('click', () => answerMount(null));
dlgOpen.addEventListener('close', () => answerMount(null));

/* ------------------------------------------------------ cambios de ubicación */
async function pollJob(jobId, onProgress) {
  const results = [];
  for (;;) {
    const s = await api(`/api/jobs/${jobId}?since=${results.length}`);
    results.push(...s.results);
    onProgress?.(s.done, s.total);
    if (s.finished) return { ...s, results };
    await sleep(250);
  }
}
function applyResult(r) {
  const it = S.byId.get(r.id);
  if (it && r.item) Object.assign(it, r.item);
}
async function applyGeo(ids, ll) {
  ids = [...new Set(ids)].filter(id => S.byId.has(id));
  const ro = ids.filter(id => !S.byId.get(id).writable);
  ids = ids.filter(id => S.byId.get(id).writable && !S.saving.has(id));
  if (ro.length) toast(`${plural(ro.length, 'fichero no editable', 'ficheros no editables')} (formato sin soporte de GPS): ${ro.slice(0, 3).map(id => S.byId.get(id).name).join(', ')}`, { err: true });
  if (!ids.length) return;
  const remove = !ll;
  const prev = new Map(ids.map(id => { const it = S.byId.get(id); return [id, { lat: it.lat, lon: it.lon, alt: it.alt }]; }));
  for (const id of ids) {
    const it = S.byId.get(id);
    if (remove) { it.lat = it.lon = it.alt = null; } else { it.lat = ll.lat; it.lon = ll.lng; it.alt = null; }
    S.saving.add(id);
  }
  map.closePopup();
  syncMarkers(ids);
  renderList();
  const what = plural(ids.length, 'elemento', 'elementos');
  const t = toast(remove ? `Quitando la ubicación de ${what}…` : `Guardando la ubicación de ${what}…`, { sticky: true, progress: true });
  let batch = null, okN = 0;
  const errors = [];
  try {
    const r = await api('/api/geo', { method: 'POST', body: remove ? { ids, remove: true } : { ids, lat: ll.lat, lon: ll.lng } });
    batch = r.batch;
    const s = await pollJob(r.job, (d, n) => t.progress(d / n));
    for (const res of s.results) {
      if (res.ok) { applyResult(res); okN++; } else { Object.assign(S.byId.get(res.id) || {}, prev.get(res.id)); errors.push(`${res.name}: ${res.error}`); }
    }
  } catch (err) {
    for (const [id, p] of prev) Object.assign(S.byId.get(id), p);
    errors.push(err.message);
  } finally {
    t.close();
    for (const id of ids) S.saving.delete(id);
    syncMarkers(ids);
    renderList();
  }
  if (okN) {
    S.undo.push(batch);
    toast(remove ? `Ubicación quitada de ${plural(okN, 'elemento', 'elementos')}` : `${plural(okN, 'elemento ubicado', 'elementos ubicados')} en ${fmtLL(ll.lat, ll.lng)}`,
      { action: { label: 'Deshacer', fn: () => revertBatch(batch) }, timeout: 9000 });
  }
  if (errors.length) toast(`No se pudo cambiar ${plural(errors.length, 'fichero', 'ficheros')}: ${errors.slice(0, 3).join(' · ')}`, { err: true, timeout: 15000 });
}
async function revertBatch(batch, force = false) {
  const t = toast('Revirtiendo…', { sticky: true, progress: true });
  let s;
  try {
    const r = await api('/api/revert', { method: 'POST', body: { batch, force } });
    s = await pollJob(r.job, (d, n) => t.progress(d / n));
  } catch (err) {
    t.close();
    toast(`No se pudo revertir: ${err.message}`, { err: true });
    return false;
  }
  t.close();
  const touched = [];
  let ok = 0;
  for (const res of s.results) if (res.ok) { applyResult(res); touched.push(res.id); ok++; }
  syncMarkers(touched.filter(id => S.byId.has(id)));
  renderList();
  S.undo = S.undo.filter(b => b !== batch);
  const conflicts = s.results.filter(r => r.conflict);
  const others = s.results.filter(r => !r.ok && !r.conflict);
  if (ok) toast(`Revertido: ${plural(ok, 'fichero', 'ficheros')}`);
  if (others.length) toast(`No se pudieron revertir ${others.length}: ${others.slice(0, 3).map(r => `${r.name}: ${r.error}`).join(' · ')}`, { err: true, timeout: 15000 });
  if (conflicts.length && !force) {
    const yes = await ask(`${plural(conflicts.length, 'fichero ha cambiado', 'ficheros han cambiado')} de ubicación después de ese cambio (${conflicts.slice(0, 3).map(r => r.name).join(', ')}${conflicts.length > 3 ? '…' : ''}). ¿Dejarlos igualmente como estaban antes de él?`, 'Revertir igualmente');
    if (yes) return revertBatch(batch, true);
  }
  return true;
}
function undoLast() {
  const b = S.undo.pop();
  if (b) revertBatch(b); else toast('No hay nada que deshacer en esta sesión (mira el historial)');
}

/* ------------------------------------------------------------------- borrar */
// Adónde va cada fichero: papelera del sistema, «Archivos eliminados» de Nextcloud o, en servidores
// sin papelera (SFTP, SMB…), a ninguna parte: eso se pregunta aparte y con el botón en rojo.
async function deleteItems(ids) {
  ids = [...new Set(ids)].filter(id => S.byId.has(id) && !S.saving.has(id));
  if (!ids.length) return;
  let modes;
  try { ({ modes } = await api('/api/delete/plan', { method: 'POST', body: { ids } })); }
  catch (err) { toast(`No se puede borrar: ${err.message}`, { err: true }); return; }
  const soft = ids.filter(id => modes[id] !== 'permanent'), hard = ids.filter(id => modes[id] === 'permanent');
  const what = n => n === ids.length && n === 1 ? `«${S.byId.get(ids[0]).name}»` : plural(n, 'elemento', 'elementos');
  const nTrash = ids.filter(id => modes[id] === 'trash').length, nCloud = ids.filter(id => modes[id] === 'nextcloud').length;
  let msg, ok;
  if (!hard.length && !nCloud) { msg = `¿Mover ${what(ids.length)} a la papelera?`; ok = 'Mover a la papelera'; }
  else if (!hard.length && !nTrash) { msg = `¿Borrar ${what(ids.length)}? ${ids.length === 1 ? 'Irá' : 'Irán'} a «Archivos eliminados» de Nextcloud, desde donde se pueden recuperar.`; ok = 'Borrar'; }
  else if (!soft.length) { msg = `¿Borrar ${what(ids.length)} definitivamente? Este servidor no tiene papelera: no se podrán recuperar.`; ok = 'Borrar definitivamente'; }
  else {
    msg = `¿Borrar ${what(ids.length)}? ` + [nTrash && `${nTrash} irán a la papelera`, nCloud && `${nCloud} a «Archivos eliminados» de Nextcloud`,
      `${hard.length} se borrarán definitivamente (su servidor no tiene papelera)`].filter(Boolean).join(', ') + '.';
    ok = 'Borrar';
  }
  if (!await ask(msg, ok, { danger: true, focusOk: !hard.length })) return;
  let left = await runDelete(soft, hard);
  if (left.length && await ask(`${plural(left.length, 'elemento no se puede', 'elementos no se pueden')} mover a la papelera (${left[0].error}): ${left.slice(0, 3).map(r => r.name).join(', ')}${left.length > 3 ? '…' : ''}. ¿Borrarlos definitivamente? No se podrán recuperar.`, 'Borrar definitivamente', { danger: true })) {
    left = await runDelete([], left.map(r => r.id));
  }
}
async function runDelete(soft, hard) {
  const ids = [...soft, ...hard];
  for (const id of ids) S.saving.add(id);
  renderList();
  const t = toast(`Borrando ${plural(ids.length, 'elemento', 'elementos')}…`, { sticky: true, progress: true });
  const gone = [], noTrash = [], errors = [];
  let mode = null;
  try {
    const r = await api('/api/delete', { method: 'POST', body: { ids: soft, hard } });
    const s = await pollJob(r.job, (d, n) => t.progress(d / n));
    for (const res of s.results) {
      if (res.ok) { gone.push(res.id); mode = mode || res.mode; } else if (res.no_trash) noTrash.push(res); else errors.push(`${res.name}: ${res.error}`);
    }
  } catch (err) { errors.push(err.message); }
  t.close();
  for (const id of ids) S.saving.delete(id);
  forgetItems(gone);
  if (gone.length) toast(plural(gone.length, 'elemento borrado', 'elementos borrados')
    + ({ trash: ' (en la papelera)', nextcloud: ' (en «Archivos eliminados» de Nextcloud)' }[mode] || ''));
  if (errors.length) toast(`No se pudo borrar ${plural(errors.length, 'fichero', 'ficheros')}: ${errors.slice(0, 3).join(' · ')}`, { err: true, timeout: 15000 });
  return noTrash;
}
// Quita de la vista lo borrado. En la lista queda seleccionado el siguiente, para seguir con Supr.
function forgetItems(ids) {
  const gone = new Set(ids);
  if (!gone.size) { renderList(); return; }
  let next = null;
  if (S.anchor && gone.has(S.anchor)) {
    const vis = S.visible.map(i => i.id), i = vis.indexOf(S.anchor);
    next = vis.slice(i + 1).find(id => !gone.has(id)) || vis.slice(0, i).reverse().find(id => !gone.has(id)) || null;
  }
  S.items = S.items.filter(it => !gone.has(it.id));
  for (const id of gone) { S.byId.delete(id); S.selected.delete(id); prevSel.delete(id); }
  if (next) { S.selected = new Set([next]); S.anchor = next; } else if (gone.has(S.anchor)) S.anchor = null;
  if (mosaicPopup?.ids?.some(id => gone.has(id))) map.closePopup();
  syncMarkers([...gone]);
  renderList();
  applySelection();
  if (next) S.rows.get(next)?.scrollIntoView({ block: 'nearest' });
  if (!viewer.hidden) {
    const cur = V.ids[V.i], before = V.ids.slice(0, V.i).filter(id => gone.has(id)).length;
    V.ids = V.ids.filter(id => !gone.has(id));
    if (!V.ids.length) closeViewer();
    else { V.i = Math.min(V.i - before, V.ids.length - 1); if (gone.has(cur)) showViewer(); else $('#vidx').textContent = V.ids.length > 1 ? `${V.i + 1} / ${V.ids.length}` : ''; }
  }
}

/* ----------------------------------------------------------------- arrastre */
let P = null;              // gesto en curso: {src, ids, x, y, active, target, ...}
let suppressClick = false;
const ghost = $('#ghost');
const panel = $('#panel');

document.addEventListener('pointerdown', e => {
  if (e.button !== 0 || P) return;
  const t = e.target;
  const row = t.closest('#list .it');
  if (row) {
    P = { src: 'list', id: row.dataset.id, x: e.clientX, y: e.clientY };
    e.preventDefault();
    listEl.focus({ preventScroll: true });
    return;
  }
  const mt = t.closest('.mosaic .mt');
  if (mt) {
    P = { src: 'mosaic', id: mt.dataset.id, ids: [mt.dataset.id], x: e.clientX, y: e.clientY };
    e.preventDefault(); e.stopPropagation();
    return;
  }
  const icon = t.closest('.leaflet-marker-icon.pm, .leaflet-marker-icon.pc');
  if (icon) {
    const layer = layerOfIcon(icon);
    if (!layer) return;
    const isCluster = typeof layer.getAllChildMarkers === 'function';
    P = { src: 'map', layer, icon, isCluster, ids: isCluster ? layer.getAllChildMarkers().map(m => m.itemId) : [layer.itemId], x: e.clientX, y: e.clientY, noDrag: S.locked };
    if (!S.locked) { e.preventDefault(); e.stopPropagation(); }
  }
}, true);
// Leaflet arranca su arrastre con mousedown: no debe verlo si arrastramos una foto.
document.addEventListener('mousedown', e => { if (P && P.src !== 'list' && !P.noDrag) e.stopPropagation(); }, true);
document.addEventListener('click', e => { if (suppressClick) { suppressClick = false; e.stopPropagation(); e.preventDefault(); } }, true);

document.addEventListener('pointermove', e => {
  if (!P) return;
  if (!P.active) {
    const dx = e.clientX - P.x, dy = e.clientY - P.y;
    if (dx * dx + dy * dy < 36) return;
    if (P.noDrag) { P = null; return; }
    if (!startDrag()) { P = null; return; }
  }
  moveDrag(e);
}, true);

document.addEventListener('pointerup', e => {
  if (!P) return;
  const p = P;
  P = null;
  if (p.active || p.src !== 'list') {
    // El click que sigue haría que Leaflet cerrase el mosaico recién abierto (preclick).
    suppressClick = true;
    setTimeout(() => { suppressClick = false; }, 0);
  }
  if (!p.active) { clickAction(p, e); return; }
  endDrag(p);
  drop(p, e);
}, true);
document.addEventListener('pointercancel', () => { if (P?.active) endDrag(P); P = null; }, true);

function startDrag() {
  if (P.src === 'list') {
    if (S.selected.has(P.id) && S.selected.size > 1) P.ids = [...S.selected].filter(id => S.byId.has(id));
    else { P.ids = [P.id]; S.selected = new Set([P.id]); S.anchor = P.id; applySelection(); }
  }
  const editable = P.ids.filter(id => S.byId.get(id)?.writable);
  if (!editable.length) { toast('Ese formato no admite ubicación (sólo lectura)', { err: true }); return false; }
  P.active = true;
  map.dragging.disable();
  document.body.classList.add('dragging');
  map.getContainer().classList.add('leaflet-dragging-items');
  if (P.src === 'map') P.icon.style.opacity = '0.35';
  const its = P.ids.slice(0, 3).map(id => S.byId.get(id)).filter(Boolean);
  ghost.innerHTML = `<div class="stack">${its.map((it, i) => `<img src="${thumbUrl(it)}" style="left:${i * 4}px;top:${i * 4}px" alt="">`).join('')}${P.ids.length > 1 ? `<span class="n">${fmtCount(P.ids.length)}</span>` : ''}</div><div class="lbl"></div>`;
  ghost.hidden = false;
  return true;
}
function moveDrag(e) {
  ghost.style.transform = `translate(${e.clientX + 14}px, ${e.clientY + 10}px)`;
  const el = document.elementFromPoint(e.clientX, e.clientY);
  let target = null;
  if (el?.closest('#panel')) target = P.src === 'list' ? null : 'list';
  else if (el?.closest('#map')) target = 'map';
  P.target = target;
  document.body.classList.toggle('over-map', target === 'map');
  panel.classList.toggle('droptarget', target === 'list');
  const n = P.ids.length;
  const lbl = ghost.querySelector('.lbl');
  lbl.classList.toggle('del', target === 'list');
  lbl.textContent = target === 'map' ? (n > 1 ? `Ubicar ${n} aquí` : 'Ubicar aquí') : target === 'list' ? 'Quitar ubicación' : '';
  if (target === 'map') {
    const ll = map.mouseEventToLatLng(e);
    coordsEl.textContent = fmtLL(ll.lat, ll.wrap().lng);
  } else coordsEl.textContent = '';
}
function endDrag(p) {
  ghost.hidden = true;
  document.body.classList.remove('dragging', 'over-map');
  panel.classList.remove('droptarget');
  map.getContainer().classList.remove('leaflet-dragging-items');
  if (p.icon) p.icon.style.opacity = '';
  map.dragging.enable();
}
function snapTarget(e, dragged) {
  // Soltar encima de otra foto: misma ubicación exacta que ella (o que el grupo, si están todas juntas).
  const el = document.elementFromPoint(e.clientX, e.clientY)?.closest('.leaflet-marker-icon.pm, .leaflet-marker-icon.pc');
  if (!el) return null;
  const layer = layerOfIcon(el);
  if (!layer) return null;
  const ms = (layer.getAllChildMarkers ? layer.getAllChildMarkers() : [layer]).filter(m => !dragged.has(m.itemId));
  if (!ms.length) return null;
  const a = ms[0].getLatLng();
  return ms.every(m => m.getLatLng().distanceTo(a) < 2) ? a : null;
}
function drop(p, e) {
  if (p.target === 'map') {
    const ll = snapTarget(e, new Set(p.ids)) || map.mouseEventToLatLng(e).wrap();
    applyGeo(p.ids, ll);
  } else if (p.target === 'list') {
    const ids = p.ids.filter(id => S.byId.get(id)?.lat != null);
    if (ids.length) applyGeo(ids, null);
  }
}
function clickAction(p, e) {
  if (p.src === 'list') { selectRow(p.id, e); return; }
  if (p.src === 'mosaic') {
    const ids = mosaicPopup?.ids || [p.id];
    openViewer(ids, Math.max(0, ids.indexOf(p.id)));
    return;
  }
  if (p.isCluster) { openMosaic(p.layer); return; }
  const id = p.layer.itemId;
  if (S.rows.has(id)) {
    S.selected = new Set([id]); S.anchor = id; applySelection();
    S.rows.get(id).scrollIntoView({ block: 'nearest' });
  }
  openViewer([id], 0);
}

/* Separador entre mapa y lista */
{
  const sp = $('#splitter');
  const w0 = LS.get('panelW', null);
  if (w0) panel.style.width = w0 + 'px';
  sp.addEventListener('pointerdown', e => {
    e.preventDefault();
    sp.setPointerCapture(e.pointerId);
    sp.classList.add('on');
    const move = ev => { panel.style.width = Math.max(260, Math.min(window.innerWidth * 0.7, window.innerWidth - ev.clientX)) + 'px'; };
    const up = () => {
      sp.classList.remove('on');
      sp.removeEventListener('pointermove', move);
      sp.removeEventListener('pointerup', up);
      LS.set('panelW', panel.offsetWidth);
      map.invalidateSize();
    };
    sp.addEventListener('pointermove', move);
    sp.addEventListener('pointerup', up);
  });
}

/* -------------------------------------------------------------------- visor */
const V = { ids: [], i: 0, ownFs: false };
const viewer = $('#viewer'), vstage = $('#vstage'), vvid = $('#vvid');
function openViewer(ids, i) {
  if (!ids.length) return;
  V.ids = ids; V.i = i;
  viewer.hidden = false;
  showViewer();
  if (!document.fullscreenElement && viewer.requestFullscreen) {
    viewer.requestFullscreen().then(() => { V.ownFs = true; }).catch(() => {});
  }
}
function showViewer() {
  const it = S.byId.get(V.ids[V.i]);
  if (!it) return closeViewer();
  vstage.querySelector('img')?.remove();
  vvid.onerror = null;
  vvid.pause(); vvid.removeAttribute('src'); vvid.removeAttribute('poster'); vvid.load();
  const msg = $('#vmsg');
  msg.textContent = '';
  if (it.kind === 'video') {
    if (['mp4', 'm4v', 'mov', 'webm'].includes(it.ext)) {
      vvid.poster = thumbUrl(it);
      vvid.onerror = () => { msg.textContent = 'El navegador no puede reproducir este vídeo (códec no soportado).'; };
      vvid.src = viewUrl(it);
      vvid.play().catch(() => {});
    } else {
      const img = new Image(); img.src = thumbUrl(it); img.alt = it.name; vstage.prepend(img);
      msg.textContent = `El navegador no reproduce .${it.ext}`;
    }
  } else {
    const img = new Image();
    img.alt = it.name;
    img.onerror = () => { msg.textContent = 'No se pudo cargar la imagen'; };
    img.src = viewUrl(it);
    vstage.prepend(img);
    const nx = S.byId.get(V.ids[V.i + 1]);
    if (nx && nx.kind === 'image') new Image().src = viewUrl(nx);
  }
  $('#vname').textContent = it.name;
  $('#vdate').textContent = fmtDate(it.date);
  const loc = $('#vloc');
  loc.textContent = it.lat != null ? fmtLL(it.lat, it.lon) : 'Sin ubicación';
  loc.classList.toggle('none', it.lat == null);
  $('#vcenter').hidden = it.lat == null;
  $('#vidx').textContent = V.ids.length > 1 ? `${V.i + 1} / ${V.ids.length}` : '';
  $('.vprev').hidden = $('.vnext').hidden = V.ids.length < 2;
}
function closeViewer() {
  vvid.onerror = null;
  vvid.pause(); vvid.removeAttribute('src'); vvid.load();
  vstage.querySelector('img')?.remove();
  viewer.hidden = true;
  if (document.fullscreenElement && V.ownFs) document.exitFullscreen().catch(() => {});
  V.ownFs = false;
}
function stepViewer(d) { if (V.ids.length > 1) { V.i = (V.i + d + V.ids.length) % V.ids.length; showViewer(); } }
document.addEventListener('fullscreenchange', () => {
  // Esc sale de la pantalla completa sin llegar a la página: cerrar también el visor.
  if (!document.fullscreenElement && V.ownFs && !viewer.hidden) { V.ownFs = false; closeViewer(); }
});
$('.vclose').addEventListener('click', closeViewer);
$('.vprev').addEventListener('click', () => stepViewer(-1));
$('.vnext').addEventListener('click', () => stepViewer(1));
$('#vdel').addEventListener('click', () => deleteItems([V.ids[V.i]]));
$('#vcenter').addEventListener('click', () => { const it = S.byId.get(V.ids[V.i]); closeViewer(); focusOnMap(it); });
vstage.addEventListener('click', e => { if (e.target === vstage) closeViewer(); });

/* ---------------------------------------------------------------- historial */
const dlgLog = $('#dlgLog');
async function showLog() {
  dlgLog.showModal();
  await renderLog();
}
async function renderLog() {
  const box = $('#logList');
  try {
    const r = await api('/api/log');
    $('#logPath').textContent = r.path;
    if (!r.batches.length) { box.innerHTML = '<p class="hint">Todavía no hay cambios.</p>'; return; }
    const label = { set: 'Ubicadas', remove: 'Ubicación quitada', revert: 'Reversión', delete: 'Borradas' };
    const ico = { set: 'pin', remove: 'pinoff', revert: 'undo', delete: 'trash' };
    const where = { trash: ' (a la papelera)', nextcloud: ' (a «Archivos eliminados» de Nextcloud)', permanent: ' (definitivamente)' };
    box.innerHTML = r.batches.map(b => `<div class="lb${b.reverted_by ? ' reverted' : ''}">
      <span class="ico ${b.action}">${svg(ico[b.action] || 'history')}</span>
      <div class="body"><div class="t1">${label[b.action] || b.action} · ${plural(b.ok, 'fichero', 'ficheros')}${b.to ? ` → ${fmtLL(b.to.lat, b.to.lon)}` : ''}${b.action === 'delete' ? where[b.mode] || '' : ''}</div>
      <div class="t2" title="${esc(b.dir)}">${new Date(b.ts).toLocaleString('es-ES')} · ${esc(b.dir)} · ${esc(b.files.join(', '))}${b.count > b.files.length ? '…' : ''}</div>
      ${b.errors ? `<div class="err">${plural(b.errors, 'error', 'errores')}</div>` : ''}</div>
      ${b.action === 'delete' ? '' : b.ok ? (b.reverted_by ? '<span class="hint">Revertido</span>' : `<button class="btn" data-batch="${b.batch}">${svg('undo')}Revertir</button>`) : ''}
    </div>`).join('');
    for (const btn of $$('button[data-batch]', box)) btn.addEventListener('click', async () => {
      btn.disabled = true;
      await revertBatch(btn.dataset.batch);
      renderLog();
    });
  } catch (err) { box.textContent = err.message; }
}
$('#btnLog').addEventListener('click', showLog);
$('#btnCloseLog').addEventListener('click', () => dlgLog.close());

/* ------------------------------------------------------------------ búsqueda */
const sIn = $('#searchInput'), sRes = $('#searchResults');
L.DomEvent.disableClickPropagation($('#search'));
L.DomEvent.disableScrollPropagation($('#search'));
async function doSearch(q) {
  q = q.trim();
  if (!q) { sRes.hidden = true; return; }
  const m = /^\s*(-?\d+(?:[.,]\d+)?)\s*[,;\s]\s*(-?\d+(?:[.,]\d+)?)\s*$/.exec(q.replace(/(\d),(\d)/g, '$1.$2').replace(/\s*,\s*/, ', '));
  if (m) {
    const lat = parseFloat(m[1]), lon = parseFloat(m[2]);
    if (Math.abs(lat) <= 90 && Math.abs(lon) <= 180) { map.setView([lat, lon], 17); pulseAt(lat, lon); sRes.hidden = true; return; }
  }
  sRes.hidden = false;
  sRes.innerHTML = '<li>Buscando…</li>';
  try {
    const r = await fetch(`https://nominatim.openstreetmap.org/search?format=jsonv2&limit=7&accept-language=es&q=${encodeURIComponent(q)}`);
    const data = await r.json();
    if (!data.length) { sRes.innerHTML = '<li>Sin resultados</li>'; return; }
    sRes.innerHTML = data.map((d, i) => `<li data-i="${i}">${esc(d.name || d.display_name.split(',')[0])}<small>${esc(d.display_name)}</small></li>`).join('');
    for (const li of $$('li[data-i]', sRes)) li.addEventListener('click', () => {
      const d = data[+li.dataset.i];
      const bb = d.boundingbox?.map(Number);
      if (bb) map.fitBounds([[bb[0], bb[2]], [bb[1], bb[3]]], { maxZoom: 17 }); else map.setView([+d.lat, +d.lon], 16);
      sRes.hidden = true;
    });
  } catch (err) { sRes.innerHTML = `<li>Error: ${esc(err.message)}</li>`; }
}
sIn.addEventListener('keydown', e => {
  if (e.key === 'Enter') { e.preventDefault(); doSearch(sIn.value); }
  if (e.key === 'Escape') { sRes.hidden = true; sIn.blur(); }
});
sIn.addEventListener('input', () => { if (!sIn.value) sRes.hidden = true; });
map.on('click', () => { sRes.hidden = true; });

/* -------------------------------------------------------------------- avisos */
function toast(msg, { err = false, action = null, sticky = false, progress = false, timeout = 6000 } = {}) {
  const el = document.createElement('div');
  el.className = 'toast' + (err ? ' err' : '');
  const span = document.createElement('span');
  span.textContent = msg;
  el.append(span);
  let bar = null;
  if (progress) { const p = document.createElement('div'); p.className = 'prog'; bar = document.createElement('b'); p.append(bar); el.append(p); }
  let timer = null;
  const close = () => { clearTimeout(timer); el.remove(); };
  if (action) {
    const b = document.createElement('button');
    b.className = 'btn';
    b.innerHTML = svg('undo') + esc(action.label);
    b.addEventListener('click', () => { close(); action.fn(); });
    el.append(b);
  }
  if (!sticky) {
    const x = document.createElement('button');
    x.className = 'btn icon'; x.title = 'Cerrar'; x.innerHTML = svg('x');
    x.style.cssText = 'width:26px;height:26px';
    x.addEventListener('click', close);
    el.append(x);
    timer = setTimeout(close, timeout);
  }
  $('#toasts').append(el);
  return { close, progress(f) { if (bar) bar.style.width = Math.round(f * 100) + '%'; } };
}
// danger: botón en rojo; focusOk: Intro acepta (si no, el foco queda en Cancelar).
function ask(msg, okLabel = 'Aceptar', { danger = false, focusOk = false } = {}) {
  return new Promise(res => {
    const d = document.createElement('dialog');
    d.innerHTML = `<div class="dlg"><p style="margin:0;line-height:1.5">${esc(msg)}</p><footer><span class="spacer"></span><button class="btn" value="no">Cancelar</button><button class="btn ${danger ? 'danger solid' : 'primary'}" value="yes"${focusOk ? ' autofocus' : ''}>${esc(okLabel)}</button></footer></div>`;
    document.body.append(d);
    d.addEventListener('close', () => { res(d.returnValue === 'yes'); d.remove(); });
    for (const b of $$('button', d)) b.addEventListener('click', () => d.close(b.value));
    d.showModal();
  });
}

/* ------------------------------------------------------------------ teclado */
document.addEventListener('keydown', e => {
  if ($('dialog[open]')) return;  // también sobre el visor (confirmación de borrar)
  if (!viewer.hidden) {
    if (e.key === 'Delete') { e.preventDefault(); deleteItems([V.ids[V.i]]); }
    else if (e.key === 'Escape') closeViewer();
    else if (e.key === 'ArrowLeft') stepViewer(-1);
    else if (e.key === 'ArrowRight' || e.key === ' ') { e.preventDefault(); stepViewer(1); }
    return;
  }
  if (P?.active && e.key === 'Escape') { endDrag(P); P = null; return; }
  const inField = /^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName) || !!e.target.closest?.('#map');
  const mod = e.ctrlKey || e.metaKey;
  if (mod && e.key.toLowerCase() === 'z' && !inField) { e.preventDefault(); undoLast(); return; }
  if (mod && e.key.toLowerCase() === 'o') { e.preventDefault(); showOpenDialog(); return; }
  if (e.key === 'F5') { e.preventDefault(); if (S.dir) openDir(S.dir, S.recursive); return; }
  if (inField) return;
  if (mod && e.key.toLowerCase() === 'a') { e.preventDefault(); S.selected = new Set(S.visible.map(i => i.id)); applySelection(); return; }
  if (e.key === 'Escape') { map.closePopup(); S.selected.clear(); applySelection(); return; }
  if (e.key === 'Delete' && S.selected.size) { e.preventDefault(); deleteItems([...S.selected]); return; }
  if (e.key === 'ArrowDown') { e.preventDefault(); moveSelection(gridColumns()); return; }
  if (e.key === 'ArrowUp') { e.preventDefault(); moveSelection(-gridColumns()); return; }
  if (S.view === 'grid' && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) { e.preventDefault(); moveSelection(e.key === 'ArrowLeft' ? -1 : 1); return; }
  if (e.key === 'Enter' && S.anchor) {
    const ids = S.visible.map(i => i.id);
    const i = ids.indexOf(S.anchor);
    if (i >= 0) openViewer(ids, i);
  }
});

/* ---------------------------------------------------------------- arranque */
renderList();
{
  const qs = new URLSearchParams(location.search);
  const last = LS.get('last', null);
  if (qs.get('dir')) {
    history.replaceState(null, '', '/');
    openDir(qs.get('dir'), qs.get('rec') === '1');
  } else if (last?.path) openDir(last.path, last.recursive);
}

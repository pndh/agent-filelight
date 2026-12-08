const categories = [
  {label: 'Review', color: '#eeab55', matches: item => item.review.length > 0},
  {label: 'Broken link', color: '#f0788b', matches: item => item.type === 'Missing'},
  {label: 'Markdown', color: '#7ed8b1', matches: item => item.type === 'Markdown'},
  {label: 'Agent artifact', color: '#b59cf2', matches: item => item.location === 'Outside repo'},
  {label: 'Other file', color: '#64b3db', matches: () => true},
];
const mapItems = new Map(data.rows.map(item => [item, categories.find(category => category.matches(item))]));
let mapScope = [];
let mapCategory = null;
let mapFile = null;

function svgElement(tag, attributes) {
  const element = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
  return element;
}

function mapTree(items) {
  const root = {name: data.project, children: [], path: []};
  const folders = new Map();
  for (const item of items) {
    const outside = item.location === 'Outside repo';
    const parts = outside
      ? [item.agent, ...item.path.slice(item.path.indexOf(' / ') + 3).split('/')]
      : ['Repository', ...item.path.split('/')];
    let parent = root;
    for (const name of parts.slice(0, -1)) {
      const path = [...parent.path, name];
      const key = JSON.stringify(path);
      if (!folders.has(key)) {
        const folder = {name, children: [], path};
        folders.set(key, folder);
        parent.children.push(folder);
      }
      parent = folders.get(key);
    }
    parent.children.push({name: item.name, item});
  }
  return {root, folders};
}

function fileSize(bytes) {
  if (bytes < 1024) return count(bytes) + ' B';
  const format = new Intl.NumberFormat(undefined, {maximumFractionDigits: 1});
  if (bytes < 1048576) return format.format(bytes / 1024) + ' KiB';
  return format.format(bytes / 1048576) + ' MiB';
}

function zoomMap(path) {
  mapScope = path;
  mapFile = null;
  drawMap();
  const up = byId('map-up');
  (up.disabled ? byId('map-weight') : up).focus({preventScroll: true});
}

function inspectMapFile(item) {
  mapFile = item;
  updateMapDetail();
  byId('map-detail').focus();
}

function updateMapDetail() {
  const detail = byId('map-detail');
  detail.hidden = !mapFile;
  if (mapFile) showDetail(mapFile, detail);
  for (const sector of byId('map-chart').querySelectorAll('[data-file]')) {
    const selected = sector.dataset.file === mapFile?.url || sector.dataset.file === mapFile?.path;
    sector.classList.toggle('chosen', selected);
    sector.setAttribute('aria-pressed', String(selected));
  }
}

function drawMap() {
  const byBytes = byId('map-weight').value === 'bytes';
  const items = data.rows.filter(item => !mapCategory || mapItems.get(item) === mapCategory);
  const {root, folders} = mapTree(items);
  const folder = folders.get(JSON.stringify(mapScope)) || root;
  mapScope = folder.path;
  byId('map-up').disabled = !mapScope.length;
  byId('map-folder').textContent = folder.name;
  byId('map-path').textContent = mapScope.join(' / ');
  const tree = d3.hierarchy(folder)
    .sum(entry => entry.item ? (byBytes ? entry.item.size : 1) : 0)
    .sort((a, b) => b.value - a.value || a.data.name.localeCompare(b.data.name));
  const legend = byId('map-legend');
  legend.replaceChildren();
  for (const category of [null, ...categories]) {
    const total = data.rows.filter(item => !category || mapItems.get(item) === category).length;
    const button = node('button', `${category?.label || 'All'} ${count(total)}`);
    button.type = 'button';
    button.setAttribute('aria-pressed', String(mapCategory === category));
    if (category) {
      const swatch = node('span', '', 'swatch');
      swatch.style.backgroundColor = category.color;
      button.prepend(swatch);
    }
    button.onclick = () => {
      mapCategory = category;
      mapFile = null;
      drawMap();
      legend.querySelector('[aria-pressed=true]').focus();
    };
    legend.append(button);
  }

  const list = byId('map-children');
  list.replaceChildren();
  for (const child of tree.children || []) {
    if (child.data.item) {
      const item = child.data.item;
      list.append(fileRow(item, () => inspectMapFile(item)));
    } else {
      const row = node('li', '');
      const button = node('button', `${child.data.name}/ · ${count(child.leaves().length)} entries`);
      button.type = 'button';
      button.onclick = () => zoomMap(child.data.path);
      row.append(button);
      list.append(row);
    }
  }

  const chart = byId('map-chart');
  const readout = byId('map-readout');
  chart.replaceChildren();
  const leaves = tree.leaves().filter(leaf => leaf.data.item);
  const zero = byBytes ? leaves.filter(leaf => leaf.value === 0).length : 0;
  const hint = zero
    ? `${count(zero)} zero-byte or missing entries are visible by file count.`
    : 'Hover or focus a slice for its path.';
  readout.textContent = hint;
  if (!tree.value) {
    chart.append(node('p', byBytes ? 'No positive-size files in this view.' : 'No entries in this view.', 'muted'));
    updateMapDetail();
    return;
  }

  d3.partition().size([2 * Math.PI, tree.height + 1])(tree);
  const depth = Math.min(5, tree.height);
  const band = 152 / depth;
  const arc = d3.arc()
    .startAngle(branch => branch.x0)
    .endAngle(branch => branch.x1)
    .padAngle(branch => Math.min(.005, (branch.x1 - branch.x0) / 5))
    .innerRadius(branch => 63 + (branch.depth - 1) * band)
    .outerRadius(branch => 62 + branch.depth * band);
  const svg = svgElement('svg', {viewBox: '-220 -220 440 440', role: 'group', 'aria-label': 'Directory sunburst'});
  const labels = [];
  for (const branch of tree.descendants()) {
    if (!branch.depth || branch.depth > depth || !branch.value) continue;
    const {item, name, path} = branch.data;
    const value = byBytes ? fileSize(branch.value) : `${count(branch.value)} entries`;
    const title = item ? `${item.path} · ${mapItems.get(item).label} · ${fileSize(item.size)}`
      : `${path.join(' / ')} · ${value}`;
    const folderColors = path?.[0] === 'Repository'
      ? ['#435877', '#3b4a63', '#323e53']
      : ['#635187', '#524372', '#42365c'];
    const fill = item ? mapItems.get(item).color : folderColors[(branch.depth - 1) % folderColors.length];
    const sector = svgElement('path', {d: arc(branch), fill, role: 'button', tabindex: '0', 'aria-label': title});
    if (item) sector.dataset.file = item.url || item.path;
    const tooltip = svgElement('title', {});
    tooltip.textContent = title;
    sector.append(tooltip);
    const activate = () => item ? inspectMapFile(item) : zoomMap(path);
    sector.onclick = activate;
    sector.onkeydown = event => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        activate();
      }
    };
    sector.onmouseenter = sector.onfocus = () => { readout.textContent = title; };
    sector.onmouseleave = sector.onblur = () => { readout.textContent = hint; };
    svg.append(sector);
    if (item || (branch.x1 - branch.x0) * (63 + (branch.depth - .5) * band) < name.length * 7 + 10) continue;
    const [x, y] = arc.centroid(branch);
    const angle = Math.atan2(y, x) * 180 / Math.PI;
    const rotation = angle < 0 ? angle + 90 : angle - 90;
    const label = svgElement('text', {x, y, transform: `rotate(${rotation},${x},${y})`, 'text-anchor': 'middle', 'dominant-baseline': 'middle', class: 'sector-label', 'aria-hidden': 'true'});
    label.textContent = name;
    labels.push(label);
  }
  svg.append(...labels);
  const total = svgElement('text', {y: -1, 'text-anchor': 'middle', class: 'map-total'});
  total.textContent = byBytes ? fileSize(tree.value) : count(tree.value);
  const unit = svgElement('text', {y: 19, 'text-anchor': 'middle'});
  unit.textContent = byBytes ? 'scanned size' : 'scanned entries';
  svg.append(total, unit);
  chart.append(svg);
  updateMapDetail();
}

byId('map-up').onclick = () => zoomMap(mapScope.slice(0, -1));
byId('map-weight').onchange = drawMap;

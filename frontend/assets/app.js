const $ = (id) => document.getElementById(id);
let catalog = {items: [], stores: []};
const selectedCategories = new Set();
let currentPage = 0;
const money = new Intl.NumberFormat('sv-SE', {minimumFractionDigits: 2, maximumFractionDigits: 2});
const retailers = {
  willys: {name: 'WILLYS', membership: 'WillysPlus', host: 'reklamblad.willys.se'},
  hemkop: {name: 'HEMKÖP', membership: 'Klubb Hemköp', host: 'hemkop.eo.se'},
  lidl: {name: 'LIDL', membership: 'Lidl Plus', host: 'www.lidl.se'},
  ica: {name: 'ICA', membership: 'Stammis', host: 'www.ica.se'},
  rusta: {name: 'RUSTA', membership: 'Club Rusta', host: 'www.rusta.com'},
  oob: {name: 'ÖOB', membership: 'ÖoB member price', host: 'www.xn--ob-eka.se'},
  jula: {name: 'JULA', membership: 'JulaClub', host: 'www.jula.se'},
};
function text(tag, value, className) { const el = document.createElement(tag); el.textContent = value; if (className) el.className = className; return el; }
function updateCategorySelection() {
  const labels = [...selectedCategories].map(id => catalog.categories?.[id] || 'Uncategorized');
  $('category-selection').textContent = labels.length === 0 ? 'All categories'
    : labels.length <= 2 ? labels.join(', ') : `${labels.length} categories selected`;
  $('category-summary').title = labels.join(', ') || 'All categories';
  $('category-options').querySelectorAll('input').forEach(input => {input.checked = selectedCategories.has(input.value);});
}
function render({resetPage = true} = {}) {
  if (resetPage) currentPage = 0;
  const query = $('search').value.toLocaleLowerCase().trim();
  const store = $('store').value;
  const range = OfferFilters.priceRange($('price-min').value, $('price-max').value);
  if (!range.error && (!$('price-min').validity.valid || !$('price-max').validity.valid)) range.error = 'Enter a valid price with up to two decimal places.';
  $('price-error').textContent = range.error;
  $('price-error').hidden = !range.error;
  $('price-min').setAttribute('aria-invalid', String(Boolean(range.error)));
  $('price-max').setAttribute('aria-invalid', String(Boolean(range.error)));
  const items = catalog.items.filter(item => OfferFilters.matches(item, {query, store, categories: [...selectedCategories], range}));
  items.sort($('sort').value === 'page' ? (a,b) => (a.page ?? Infinity) - (b.page ?? Infinity) || a.title.localeCompare(b.title, 'sv') : (a,b) => a.title.localeCompare(b.title, 'sv'));
  $('result-count').textContent = `${items.length} advertised product${items.length === 1 ? '' : 's'}${store ? ' at this store' : ' across your local stores'}`;
  const page = OfferFilters.paginate(items, currentPage);
  currentPage = page.page;
  document.querySelectorAll('[data-page-status]').forEach(label => {
    label.textContent = items.length ? `${page.first}–${page.last} of ${items.length} · Page ${page.page + 1}/${page.totalPages}` : '0 offers';
  });
  document.querySelectorAll('.previous-page').forEach(button => {button.disabled = page.page === 0 || !items.length;});
  document.querySelectorAll('.next-page').forEach(button => {button.disabled = page.page === page.totalPages - 1 || !items.length;});
  const fragment = document.createDocumentFragment();
  page.items.forEach(item => {
    const card = $('product-template').content.cloneNode(true);
    const retailer = retailers[item.retailer] || retailers.willys;
    const isCampaign = item.page === null;
    const from = item.valid_from;
    const until = item.valid_until?.slice(0, 10);
    card.querySelector('.retailer').textContent = retailer.name;
    card.querySelector('h3').textContent = item.title;
    card.querySelector('h3').after(text('span', catalog.categories?.[item.category] || 'Uncategorized', 'category-badge'));
    card.querySelector('.page').textContent = item.retailer === 'lidl' && from && until ? `${from} – ${until}`
      : isCampaign ? 'In-store offer' : `Leaflet · p. ${item.page}`;
    card.querySelector('.description').textContent = item.description || '';
    card.querySelector('.description').hidden = !item.description;
    const price = card.querySelector('.price');
    if (item.price) {
      price.textContent = isCampaign ? item.price_label : `${item.price.quantity > 1 ? item.price.quantity + ' for ' : ''}${money.format(item.price.amount_ore / 100)} kr${item.price.quantity === 1 && item.price.unit === 'kg' ? ' / kg' : ''}`;
      const membership = item.price.membership_required === true ? ` · ${retailer.membership}` : '';
      const deposit = item.price.deposit_additional === true ? ' · plus deposit' : '';
      const alternatives = (item.price.alternatives || []).map(p => `${p.quantity} for ${money.format(p.amount_ore / 100)} kr${p.membership_required === true ? ' with ' + retailer.membership : ''}${p.deposit_additional === true ? ' plus deposit' : ''}`);
      const source = {ai_image_reviewed: 'AI image review', ai_image_extracted: 'AI read from leaflet image', retailer_reported: 'Retailer-reported price'}[item.price.status] || 'Suggested price';
      const limit = item.purchase_limit ? ` · ${item.purchase_limit}` : '';
      const shortConditions = [item.price.membership_required === true ? retailer.membership : '',
        item.price.deposit_additional === true ? '+ deposit' : '', item.purchase_limit || ''].filter(Boolean);
      if (item.price.membership_required == null) shortConditions.push('Check membership terms');
      card.querySelector('.price-conditions').textContent = shortConditions.join(' · ');
      card.querySelector('.price-note').textContent = `${source}${membership}${deposit}${limit} · confirm ${isCampaign && !item.image_extraction ? 'in store' : 'in leaflet'}${alternatives.length ? ' · Also: ' + alternatives.join('; ') : ''}`;
    } else if (item.price_status === 'pending') {
      price.textContent = 'Price pending'; price.classList.add('unknown');
      card.querySelector('.price-note').textContent = 'The price is still being read from the leaflet image';
    } else {
      price.textContent = ['rusta', 'oob', 'jula'].includes(item.retailer) && item.price_label ? item.price_label
        : isCampaign ? 'Check price in store' : 'See price in leaflet';
      price.classList.add('unknown');
      if (item.membership_required === true) card.querySelector('.price-conditions').textContent = retailer.membership;
      card.querySelector('.price-note').textContent = item.image_extraction ? 'AI read from leaflet image · confirm in leaflet'
        : isCampaign ? 'See the offer details for the retailer’s wording' : 'The printed price needs a closer look';
    }
    item.stores.filter(s => !store || s.id === store).forEach(s => {
      const link = text('a', s.name.replace(/^Willys\s+/i, '') + ' ↗');
      // Only expected retailer HTTPS links are navigable.
      try {const url = new URL(item.offer_url || s.leaflet_url); if (url.protocol === 'https:' && url.hostname === retailer.host) link.href = url.href;} catch {}
      link.target = '_blank'; link.rel = 'noopener noreferrer';
      const sourceLink = item.offer_url ? 'open retailer offer' : isCampaign ? 'open leaflet' : `open leaflet page ${item.page}`;
      link.title = `${s.name} · ${s.address} · ${sourceLink}`;
      card.querySelector('.store-links').append(link);
    });
    if (item.retailer === 'oob') {
      try {
        const leaflet = new URL(item.stores[0]?.leaflet_url);
        if (leaflet.protocol === 'https:' && leaflet.hostname === 'ipaper.ipapercms.dk' && leaflet.pathname === '/oob/') {
          (item.leaflet_pages?.length ? item.leaflet_pages : [null]).forEach(page => {
            const link = text('a', page === null ? 'ÖoB weekly leaflet ↗' : `ÖoB leaflet · p. ${page} ↗`);
            if (page !== null) leaflet.searchParams.set('page', page);
            link.href = leaflet.href; link.target = '_blank'; link.rel = 'noopener noreferrer';
            card.querySelector('.store-links').append(link);
          });
        }
      } catch {}
    }
    const stockText = item.in_stock_at_store === true ? 'Listed in stock when collected.'
      : item.in_stock_at_store === false ? 'Listed out of stock when collected.' : '';
    card.querySelector('.source-text').textContent = [item.source_text, stockText].filter(Boolean).join(' · ');
    if (isCampaign) {
      const dates = [from && `From ${from}`, until && `Through ${until}`].filter(Boolean);
      card.querySelector('.date-note').textContent = dates.length ? `Retailer dates: ${dates.join(' · ')}. Confirm availability in store.` : 'Confirm dates and availability in store.';
    } else {
      card.querySelector('.date-note').textContent = item.page_date_ranges.length ? `Dates printed on this page: ${item.page_date_ranges.map(r => r.from + ' – ' + r.to).join('; ')}. These may cover different campaigns. Check this item's dates, membership conditions and availability in the leaflet.` : 'Check the leaflet for dates, membership conditions and availability.';
    }
    fragment.append(card);
  });
  $('products').replaceChildren(fragment);
  $('message').hidden = items.length > 0;
  $('message').textContent = range.error || (catalog.items.length ? 'No offers match these filters. Adjust the price range, category, store or search, or choose Clear filters.' : 'No offers to show. Run python -m grocery fetch to refresh offers.');
}
const MUNICIPALITY_KEY = 'fyndkollen.municipality';
async function fetchCatalog(municipality) {
  const response = await fetch(municipality ? `/api/catalog?municipality=${encodeURIComponent(municipality)}` : '/api/catalog');
  if (response.status === 400 && municipality) return null;
  if (!response.ok) throw new Error('Could not load offers');
  return response.json();
}
async function load() {
  $('reload').disabled = true; $('products').setAttribute('aria-busy', 'true');
  try {
    const wanted = $('municipality').value || localStorage.getItem(MUNICIPALITY_KEY) || 'Södertälje';
    catalog = await fetchCatalog(wanted) || await fetchCatalog('Södertälje') || await fetchCatalog('');
    const municipalities = catalog.municipalities || [];
    if (!catalog.municipality && municipalities.length) catalog = await fetchCatalog(municipalities[0].name);
    if (catalog.municipality) localStorage.setItem(MUNICIPALITY_KEY, catalog.municipality);
    $('municipality').replaceChildren(...municipalities.map(m => new Option(`${m.name} (${m.stores} store${m.stores === 1 ? '' : 's'})`, m.name)));
    $('municipality').value = catalog.municipality || '';
    $('municipality').disabled = municipalities.length < 2;
    const counts = new Map();
    catalog.items.forEach(item => {const id = item.category || 'uncategorized'; counts.set(id, (counts.get(id) || 0) + 1);});
    const categoryLegend = text('legend', 'Choose categories to include', 'sr-only');
    $('category-options').replaceChildren(categoryLegend);
    [...counts].sort(([a], [b]) => (catalog.categories?.[a] || a).localeCompare(catalog.categories?.[b] || b)).forEach(([id, count]) => {
      const label = document.createElement('label');
      const checkbox = document.createElement('input');
      checkbox.type = 'checkbox'; checkbox.value = id;
      label.append(checkbox, text('span', `${catalog.categories?.[id] || 'Uncategorized'} (${count})`));
      $('category-options').append(label);
    });
    for (const id of selectedCategories) if (!counts.has(id)) selectedCategories.delete(id);
    updateCategorySelection();
    const selected = $('store').value;
    $('store').replaceChildren(new Option('All stores', ''));
    catalog.stores.forEach(s => $('store').append(new Option(s.name, s.id)));
    if (catalog.stores.some(s => s.id === selected)) $('store').value = selected;
    $('store-count').textContent = catalog.stores.length;
    const place = catalog.municipality || [...new Set(catalog.stores.map(s => s.city))].join(', ');
    if (place) {
      document.querySelector('.location-region').textContent = catalog.municipality ? 'Stockholm County' : 'Sweden';
      $('footer-location').textContent = `${place}${catalog.municipality ? ', Stockholm County' : ''}, Sweden`;
      document.title = `Fyndkollen – offers in ${place}`;
    }
    const date = catalog.last_observed_at ? new Intl.DateTimeFormat('en-GB', {day: 'numeric', month: 'short', year: 'numeric', timeZone: 'Europe/Stockholm'}).format(new Date(catalog.last_observed_at)) : 'Not collected yet';
    $('observed').textContent = `Last collected: ${date}${catalog.catalog_source === 'saved_file' ? '. Showing the shared saved catalog.' : ''}${catalog.last_run && ['failed','partial'].includes(catalog.last_run.status) ? '. Latest refresh incomplete; showing saved offers.' : ''}`;
    $('stores').replaceChildren(...catalog.stores.map(s => { const el = text('article', '', 'store-card'); el.append(text('h3', s.name), text('p', s.address)); return el; }));
    render({resetPage: false});
  } catch (error) {
    $('message').hidden = false; $('message').textContent = 'Could not load products. Please try Refresh view again.';
    $('result-count').textContent = 'Offers unavailable';
    $('observed').textContent = 'Collection status unavailable';
  } finally { $('reload').disabled = false; $('products').setAttribute('aria-busy', 'false'); }
}
$('search').addEventListener('input', render);
$('municipality').addEventListener('change', () => {
  localStorage.setItem(MUNICIPALITY_KEY, $('municipality').value);
  $('store').value = '';
  load();
});
$('store').addEventListener('change', render);
$('sort').addEventListener('change', render);
document.querySelectorAll('input[name="offer-view"]').forEach(input => input.addEventListener('change', () => {
  if (input.checked) $('products').dataset.view = input.value;
}));
function changePage(direction) {
  currentPage += direction;
  render({resetPage: false});
  document.querySelector('.view-toolbar').scrollIntoView({block: 'start'});
}
document.querySelectorAll('.previous-page').forEach(button => button.addEventListener('click', () => changePage(-1)));
document.querySelectorAll('.next-page').forEach(button => button.addEventListener('click', () => changePage(1)));
['price-min', 'price-max'].forEach(id => $(id).addEventListener('input', render));
$('category-options').addEventListener('change', event => {
  const input = event.target;
  if (input.type !== 'checkbox') return;
  if (input.checked) selectedCategories.add(input.value); else selectedCategories.delete(input.value);
  updateCategorySelection();
  render();
});
$('all-categories').addEventListener('click', () => {
  selectedCategories.clear();
  updateCategorySelection();
  render();
});
document.addEventListener('click', event => {
  if (!$('category-picker').contains(event.target)) $('category-picker').open = false;
});
$('category-picker').addEventListener('keydown', event => {
  if (event.key === 'Escape') {
    $('category-picker').open = false;
    $('category-summary').focus();
  }
});
$('clear-filters').addEventListener('click', () => {
  ['search', 'store', 'price-min', 'price-max'].forEach(id => {$(id).value = '';});
  selectedCategories.clear();
  updateCategorySelection();
  $('category-picker').open = false;
  $('sort').value = 'az';
  render();
});
$('reload').addEventListener('click', load);
load();

/* Shared by the browser and the small Node regression checks. */
(function (root) {
  function priceRange(minimum, maximum) {
    const parse = value => String(value).trim() === '' ? null : Math.round(Number(value) * 100);
    const min = parse(minimum), max = parse(maximum);
    const error = [min, max].some(value => value !== null && (!Number.isFinite(value) || value < 0))
      ? 'Enter a valid price of zero or more.'
      : min !== null && max !== null && min > max ? 'Minimum price must not exceed maximum price.' : '';
    return {min, max, error, active: min !== null || max !== null};
  }
  function matches(item, filters) {
    const range = filters.range;
    if (range.error) return false;
    if (filters.query && !`${item.title} ${item.description || ''}`.toLocaleLowerCase().includes(filters.query.toLocaleLowerCase())) return false;
    if (filters.store && !item.stores.some(store => store.id === filters.store)) return false;
    if (filters.categories?.length && !filters.categories.includes(item.category || 'uncategorized')) return false;
    if (range.active) {
      const amount = item.price?.amount_ore;
      if (!Number.isInteger(amount) || (range.min !== null && amount < range.min) || (range.max !== null && amount > range.max)) return false;
    }
    return true;
  }
  function paginate(items, requestedPage, pageSize = 24) {
    const totalPages = Math.max(1, Math.ceil(items.length / pageSize));
    const page = Math.max(0, Math.min(Number.isInteger(requestedPage) ? requestedPage : 0, totalPages - 1));
    const start = page * pageSize;
    return {items: items.slice(start, start + pageSize), page, totalPages,
      first: items.length ? start + 1 : 0, last: Math.min(start + pageSize, items.length)};
  }
  const api = {priceRange, matches, paginate};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.OfferFilters = api;
})(globalThis);

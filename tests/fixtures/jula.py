import json

from grocery import jula


def page(component, fields):
    main = [{"componentName": component, "fields": fields}]
    props = {"layoutData": {"sitecore": {"route": {"placeholders": {"jula-main": main}}}}}
    return '<script id="__NEXT_DATA__" type="application/json">' + json.dumps({"props": {"pageProps": props}}) + '</script>'


def product(article, name, *, kind="Campaign", amount=199, from_price=False, tags=(), store=True, variants=False,
            locations=("425",), limit=None):
    return {"id": article, "productId": "01" + article, "title": name,
            "url": f"/catalog/hem/produkt-{article}/", "expired": False, "isSellableInStore": store,
            "isSellableOnWeb": True, "hasMultipleVariants": variants, "brand": {"title": "Hard Head"},
            "productInStockAtStores": [{"id": sid} for sid in locations], "productInStockAtStoresCount": len(locations),
            "productTags": [{"type": kind, "text": text} for kind, text in tags],
            "displayPrice": {"priceType": kind, "fromPrice": from_price, "priceIncVat": {"value": amount},
                             "validTo": "2027-01-13T22:59:59+00:00", "maxPurchaseQuantity": limit}}


def listing(cards, total=None):
    if total is None:
        total = len(cards)
    return {"products": cards, "itemsShown": len(cards), "total": total, "hasNextPage": len(cards) < total}


def jula_pages():
    club = product("001234", "Korg", kind="JulaClub", amount=29.90, limit=2)
    campaign = product("004321", "Låda", locations=("420",))
    multipack = product("004322", "Lampor", kind="Base", tags=(("QtyBasedOffer", "2 för 1 199.-"),))
    variable = product("004323", "Hyllplan", amount=34.90, from_price=True, variants=True, locations=())
    online = product("004324", "Lagerhylla", store=False)
    ordinary = product("004325", "Diskborste", kind="Base")
    flexible = product("004326", "Burkar", kind="Base", tags=(("QtyBasedOffer", "3 för 2"),))
    other_club = product("001235", "Extra korg", kind="JulaClub")
    cards = [club, campaign, multipack, variable, online, ordinary, flexible]
    stores = [{"id": "425", "name": "Södertälje", "city": "Södertälje", "isActive": True,
               "streetAddress": "Klastorpsvägen 18", "postalCode": "152 42", "url": "/vara-varuhus/sodertalje/"},
              {"id": "420", "name": "Kungens Kurva", "city": "Kungens Kurva", "isActive": True}]
    return {jula.STORES_URL: page("StoreList", {"stores": stores}),
            jula.WEEKLY_URL: page("ProductList", listing(cards[:3], len(cards))),
            jula.WEEKLY_URL + f"?pl-pageSize={len(cards)}": page("ProductList", listing(cards)),
            jula.CLUB_URL: page("ProductList", listing([club, other_club]))}

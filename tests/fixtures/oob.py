import json

from grocery import oob


def page(page_type, **content):
    return json.dumps({"components": {"content": {"type": page_type, "value": content}}})


def card(code, name, *, sale="39,90:-", original=None, labels=(), member=False, stock="Endast i varuhus"):
    return {"contentType": "ItemEntry", "content": {"skuCode": code, "name": name,
            "url": f"/hushall/produkt-{code}/", "formattedStockStatus": stock, "hasPrice": True,
            "isPriceForMembersOnly": member, "brand": "", "shortDescription": "",
            "formattedSalesInfo": {"currencyCode": "SEK", "formattedSale": sale, "formattedOriginal": original,
                                   "labels": [{"type": 2, "name": label} for label in labels]}}}


def oob_pages():
    featured = [card("101", "Diskmedel", sale="19,90:-", original="24,90:-"),
                card("102", "Läsk", labels=("8 för 119:- +pant", "8 för 149:-"), member=True),
                card("103", "Lösviktsgodis", labels=("Lösgodis 79.90kr/kg max 4",)),
                card("104", "Servetter"),
                card("105", "Presentask", original="49,90:-", stock="Endast online"),
                card("106", "Garn", labels=("3 för 2",))]
    block = {"contentType": "ExtendedListBlock", "content": {"title": "Veckans bästa fynd",
             "bottomLink": {"href": oob.LEAFLET_URL}, "mainContentArea": {"items": featured}}}
    other_block = {"contentType": "ExtendedListBlock", "content": {"title": "Inspiration", "bottomLink": None,
                   "mainContentArea": {"items": [card("107", "Vas", original="59,90:-")]}}}
    stores = [{"storeId": "34620", "name": "Södertälje", "city": None,
               "contentUrl": "/kundservice/vara-varuhus/sodertalje/", "street": "Morabergsvägen 27",
               "postalCode": "152 42"},
              {"storeId": "4250", "city": "Strängnäs", "name": "Strängnäs"}]
    return {oob.STORES_URL: page("StoreListPageModel", storeListSearchResult={"stores": stores}),
            oob.HOME_URL: page("HomePageModel", mainContentArea={"items": [other_block, block]})}

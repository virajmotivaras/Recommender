import json

from grocery import rusta


def store(sid, location, street, city="Södertälje"):
    fields = {"storeId": sid, "name": f"{city} - {location}", "street": street, "postalCode": "152 42",
              "city": city}
    return {"url": f"/sv-se/varuhus/rusta-{location.lower()}",
            "content": {key: {"$c": value} for key, value in fields.items()}}


def product(code, title, *, price=49.90, original=79.90, member=None, online=True, in_store=True,
            promotion=None, badge=None, multi=None, member_combo=False, box_price=0):
    return {"code": code, "variationCode": code, "displayName": title, "subTitle": "6-pack",
            "url": f"/sv-se/inredning/produkt-{code}", "buyableInStore": in_store, "buyableOnline": online,
            "memberPrice": member is not None, "hasMemberMultiComboPromotion": member_combo,
            "campaignLabel": {"text": badge} if badge else None, "promotionName": promotion,
            "price": {"current": {"inclVat": price}, "original": {"inclVat": original},
                      "memberCurrent": {"inclVat": member} if member is not None else None,
                      "multiPrice": multi, "boxPrice": box_price, "comparisonUnit": "/kilo"}}


def page(url, **data):
    payload = {"url": url.removeprefix(rusta.ORIGIN), **data}
    return "<script>window.CURRENT_PAGE = " + json.dumps(payload) + ";</script>"


def listing_url(url, number, sort="PRICE_ASCENDING"):
    url = f"{url}?sortBy={sort}"
    return url if number == 1 else f"{url}&page={number}"


def rusta_pages():
    member = product("301", "Akustikpanel", price=249, original=249, member=199, badge="Club")
    weekly_cards = [product("201", "Hushållspapper", online=False), member,
                    product("202", "Golvlampa", in_store=False),
                    product("203", "Vinylgolv", price=169, original=189, box_price=336.31)]
    club_cards = [member, product("302", "Värmeljus", price=39.90, original=39.90, badge="3 för 2",
                                  promotion="Tag 3 betala för 2", member_combo=True),
                  product("303", "Godis", price=46.90, original=46.90, badge="2 för", promotion="2 för 60:-",
                          multi=60, member_combo=True)]
    pages = {rusta.STORES_URL: page(rusta.STORES_URL, stores=[store(26, "Moraberg", "Klastorpsvägen 12"),
             store(100, "Vasa", "Genetaleden 7"), store(50, "Tumba", "Exempelvägen", "Tumba")])}
    for listing, cards in ((rusta.WEEKLY_URL, weekly_cards), (rusta.CLUB_URL, club_cards)):
        for number, products in enumerate((cards[:2], cards[2:]), 1):
            url = listing_url(listing, number)
            pages[url] = page(url, products=products, pageNumber=number, totalProductCount=len(cards), countPerPage=2,
                              sortOptions={"value": "PRICE_ASCENDING"})
    return pages

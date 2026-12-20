import pytest

from backend.app.market_data.kotak_catalog import KotakInstrumentCatalog


def test_catalog_loads_only_valid_active_nse_rows_in_memory():
    csv_text = (
        "pSymbol,pGroup,pInstType,pExchSeg,pSymbolName,pTrdSymbol,pOptionType,lExpiryDate,dStrikePrice;,dTickSize ,lLotSize \n"
        "11536,EQ,,nse_cm,RELIANCE,RELIANCE-EQ,,,0,1,1\n"
        "98765,,OPTIDX,nse_fo,NIFTY,NIFTY27JAN27000CE,CE,1790000000,2700000,5,65\n"
    )
    catalog = KotakInstrumentCatalog(http_get=lambda _url: csv_text)
    count = catalog.refresh(["https://lapi.kotaksecurities.com/master.csv"])
    assert count == 2
    equities = catalog.search(kind="EQUITY")
    assert equities[0].instrument.symbol == "RELIANCE-EQ"
    options = catalog.search(query="NIFTY", kind="INDEX_OPTION")
    assert options[0].instrument.token == "98765"
    assert catalog.loaded_at is not None


def test_catalog_rejects_empty_or_unknown_schema_without_replacing_existing():
    catalog = KotakInstrumentCatalog(http_get=lambda _url: "bad,data\nx,y\n")
    with pytest.raises(ValueError):
        catalog.refresh(["https://lapi.kotaksecurities.com/master.csv"])
    assert catalog.count == 0


def test_catalog_selection_resolves_only_current_catalogue_symbols():
    csv_text = (
        "pSymbol,pGroup,pInstType,pExchSeg,pSymbolName,pTrdSymbol,pOptionType,lExpiryDate,dStrikePrice;,dTickSize ,lLotSize \n"
        "11536,EQ,,nse_cm,RELIANCE,RELIANCE-EQ,,,0,1,1\n"
    )
    catalog = KotakInstrumentCatalog(http_get=lambda _url: csv_text)
    catalog.refresh(["https://lapi.kotaksecurities.com/master.csv"])
    assert catalog.resolve_symbols(["RELIANCE-EQ"])[0].token == "11536"
    with pytest.raises(ValueError):
        catalog.resolve_symbols(["FAKE"])

def test_catalog_resolves_unique_keys_and_rejects_ambiguous_symbols():
    csv_text = "\\n".join([
        "pSymbol,pGroup,pInstType,pExchSeg,pSymbolName,pTrdSymbol,pOptionType,lExpiryDate,dStrikePrice;,dTickSize ,lLotSize",
        "11536,EQ,,nse_cm,RELIANCE,RELIANCE-EQ,,,0,1,1",
        "98765,,OPTIDX,nse_fo,RELIANCE,RELIANCE-EQ,CE,1790000000,2700000,5,65",
    ])
    catalog = KotakInstrumentCatalog(http_get=lambda _url: csv_text)
    catalog.refresh(["https://lapi.kotaksecurities.com/master.csv"])

    selected = catalog.resolve_keys(["NSE:11536", "NFO:98765"])
    assert [item.token for item in selected] == ["11536", "98765"]
    with pytest.raises(ValueError, match="ambiguous"):
        catalog.resolve_symbols(["RELIANCE-EQ"])

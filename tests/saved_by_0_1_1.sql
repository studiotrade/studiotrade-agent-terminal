BEGIN TRANSACTION;
CREATE TABLE events (id integer primary key, watch integer not null, time real not null,
    body text not null, delivered real);
CREATE TABLE notes (key text primary key, saved real not null, body text not null);
INSERT INTO "notes" VALUES('markets:bybit:id-source-symbol-asset-kind-unit-link-name-region-units-words-perp-future-spot-token-stock-options-official-index-loan',1797927720.0,'[{"id": "bybit:BTCUSDT", "source": "bybit", "symbol": "BTCUSDT", "asset": "crypto:BTC", "kind": "perp", "unit": "USDT", "link": "ticker_only", "name": "", "region": "", "units": 1.0, "words": ""}, {"id": "bybit:1000PEPEUSDT", "source": "bybit", "symbol": "1000PEPEUSDT", "asset": "crypto:PEPE", "kind": "perp", "unit": "USDT", "link": "ticker_only", "name": "", "region": "", "units": 1000.0, "words": ""}, {"id": "bybit:SHIB1000USDT", "source": "bybit", "symbol": "SHIB1000USDT", "asset": "crypto:SHIB1000", "kind": "perp", "unit": "USDT", "link": "ticker_only", "name": "", "region": "", "units": 1.0, "words": ""}, {"id": "bybit:SHIB1000PERP", "source": "bybit", "symbol": "SHIB1000PERP", "asset": "crypto:SHIB1000", "kind": "perp", "unit": "USDC", "link": "ticker_only", "name": "", "region": "", "units": 1.0, "words": ""}, {"id": "bybit:TSLAUSDT", "source": "bybit", "symbol": "TSLAUSDT", "asset": "stock:TSLA", "kind": "perp", "unit": "USDT", "link": "ticker_only", "name": "", "region": "US", "units": 1.0, "words": ""}, {"id": "bybit:spot/SHIBUSDT", "source": "bybit", "symbol": "SHIBUSDT", "asset": "crypto:SHIB", "kind": "spot", "unit": "USDT", "link": "ticker_only", "name": "", "region": "", "units": 1.0, "words": ""}]');
INSERT INTO "notes" VALUES('learned:bybit:TSLAUSDT:id-source-symbol-asset-kind-unit-link-name-region-units-words-perp-future-spot-token-stock-options-official-index-loan',1797927720.0,'{}');
INSERT INTO "notes" VALUES('busiest:[''bybit:SHIB1000USDT'', ''bybit:SHIB1000PERP'']',1797927720.0,'"bybit:SHIB1000USDT"');
INSERT INTO "notes" VALUES('last:bybit:SHIB1000PERP',1797927720.0,'{"price": 0.01, "time": "2026-12-22T08:22:00Z"}');
INSERT INTO "notes" VALUES('last:bybit:SHIB1000USDT',1797927720.0,'{"price": 0.01, "time": "2026-12-22T08:22:00Z"}');
INSERT INTO "notes" VALUES('last:bybit:BTCUSDT',1797927720.0,'{"price": 70000.0, "time": "2026-12-22T08:22:00Z"}');
INSERT INTO "notes" VALUES('last:bybit:1000PEPEUSDT',1797927720.0,'{"price": 2e-05, "time": "2026-12-22T08:22:00Z"}');
INSERT INTO "notes" VALUES('health:bybit',1797927720.0,'{"last_answer": "2026-12-22T08:22:00Z", "failing": null}');
INSERT INTO "notes" VALUES('last:bybit:spot/SHIBUSDT',1797927720.0,'{"price": 1e-05, "time": "2026-12-22T08:22:00Z"}');
CREATE TABLE watches (id integer primary key, target text not null, market text not null,
    rule text not null, level real, created real not null, last_seen real, last_price real,
    silent integer not null default 0, done real, newest real);
INSERT INTO "watches" VALUES(1,'SHIB1000','bybit:SHIB1000USDT','below',0.009,1797927720.0,1797927720.0,0.01,0,NULL,1797927720.0);
INSERT INTO "watches" VALUES(2,'bybit:SHIB1000PERP','bybit:SHIB1000PERP','above',0.012,1797927720.0,1797927720.0,0.01,0,NULL,1797927720.0);
INSERT INTO "watches" VALUES(3,'bybit:SHIB1000USDT','bybit:SHIB1000USDT','above',0.02,1797927720.0,1797927720.0,0.01,0,1797927720.0,1797927720.0);
INSERT INTO "watches" VALUES(4,'bybit:BTCUSDT','bybit:BTCUSDT','above',80000.0,1797927720.0,1797927720.0,70000.0,0,NULL,1797927720.0);
INSERT INTO "watches" VALUES(5,'bybit:1000PEPEUSDT','bybit:1000PEPEUSDT','below',1.0e-05,1797927720.0,1797927720.0,2.0e-05,0,NULL,1797927720.0);
INSERT INTO "watches" VALUES(6,'bybit:spot/SHIBUSDT','bybit:spot/SHIBUSDT','below',9.0e-06,1797927720.0,1797927720.0,1.0e-05,0,NULL,1797927720.0);
COMMIT;

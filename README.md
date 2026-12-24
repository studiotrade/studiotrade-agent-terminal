# Studiotrade Agent Terminal

A trading terminal with no screen. Your AI agents ask it for prices, order books and history, and it tells them how old each number is and what's missing.

## Why

Trading terminals were built for people. They have charts, colors and a lot of windows, and an agent can't use any of that. So agents go and fetch prices themselves, and they get things wrong in ways that are hard to spot.

Here's a real one. Tesla now trades around the clock on crypto exchanges, weekends included, while the actual shares stop from Friday evening until Sunday night in New York. Ask an agent on a Sunday morning whether the crypto version looks cheap, and it may compare a price from this second with a share price from Friday. The gap looks like an opportunity. It might just be old news.

Another: STX is a crypto token, and it's also the ticker for Seagate, the hard drive company. An agent that picks the wrong one won't know.

I built this because my own agents kept running into problems like these.

## How it works

**It knows the difference between a thing and the places it trades.** Tesla is one asset. It has several markets: the shares themselves, perpetual futures on venues like Bybit and Hyperliquid, and a token that trades on Bybit. Ask for Tesla and you get the ones it covers side by side, compared with the real share price.

**Every price says where it came from and how old it is.** If something is old, missing or looks wrong, the answer says so in plain words.

**It asks when it isn't sure.** If you ask for STX, it tells you there are two and lets you choose.

## Mistakes it saves your agent from

All of these came up while building it.

- **Counting everything twice.** Open interest is how much is still open in a market. Bybit and Hyperliquid count the buyer and the seller, so their number is double. Hyperliquid's documentation doesn't mention it. We found out by adding up its public accounts, and a check repeats that sum.
- **Mixing up dollars and coins.** On Deribit's main bitcoin contract, an order for 30,000 means $30,000. Read it as coins and it looks like more than a billion dollars.
- **Trusting a name.** Anyone can list a token on Hyperliquid. One called PUMP trades at about a thirtieth of the real one's price, and the real one is listed as UPUMP.
- **Assuming the same bet has the same rules.** Polymarket and Kalshi both take bets on bitcoin touching a price. Kalshi uses an average that drops the highest and lowest fifth, so a quick spike may not count there. Every line in an `odds` answer comes with its own rules, word for word.

## What a question looks like

This is the Tesla question at 3:46 in the morning on a Wednesday, New York time, with a few fields left out. Some US shares trade overnight on weeknights, so the real price here is only as old as the free data always is:

```text
$ agent-terminal price tesla

"real":      390.51    last trade 15 minutes ago, overnight trading
"markets":
  bybit:TSLAUSDT          390.50    0.9 seconds old    0.002% below the real share
  hyperliquid:xyz:TSLA    390.28    1.1 seconds old    0.06% below the real share
"warnings":
  Regular US trading is closed, but overnight trading is on, so some real
  shares are moving. The real share price is 15 minutes old, so gaps against
  it may be out of date. Regular trading opens at 2026-12-23T14:30:00Z.
```

The real output is JSON, so any agent can read it.

## Set it up

Give this to your agent:

```text
Set up the Studiotrade Agent Terminal for me from
https://github.com/studiotrade/studiotrade-agent-terminal

Read AGENTS.md first, and set up the skill. Then ask it for the price of
Tesla and explain the answer to me, including any warnings and anything
that's missing.
```

It needs Python 3.11 or newer. Most prices work without an account.

### Use it from Python

```python
from agent_terminal import Terminal

answer = Terminal().price("TSLA")
```

While `agent-terminal serve` is running, other programs on your computer can ask it too, at `http://127.0.0.1:8125/v1/price?target=TSLA`. There's no password, so any program or person using that computer can read prices from it, change your watches and take your alerts. It never answers `portfolio`. Only run it on a computer that's just yours.

### Real share prices

Prices for the actual US shares come from [Alpaca](https://alpaca.markets), which needs a free key. You can open a paper trading account there with only an email address, and it can't touch real money. Your agent can tell you where to put the key. Please don't paste it into a chat.

### Your own Bybit account

`portfolio` shows what you hold and which orders are waiting. Positions are linked to assets, so a bitcoin perpetual, an inverse contract and the coins themselves add up to one figure. Options are listed beside it and aren't added in, because Bybit doesn't say how its delta is counted.

1. Make an API key on Bybit that's read-only. Any other kind is refused.
2. Put it in `~/.agent-terminal/config.json` yourself. `uid` is your account number, and you can add more than one account. Please don't paste a key into a chat.

   ```json
   {"bybit": {"accounts": {"main": {"key": "...", "secret": "...", "uid": "12345678"}}}}
   ```

3. Run `chmod 600 ~/.agent-terminal/config.json`.

## What it can do today

| Command | What you get |
| --- | --- |
| `find` | An asset and every market it trades on |
| `price` | The price everywhere it trades, compared with the real thing |
| `history` | Past prices, or past funding rates and what they add up to in a year |
| `book` | The order book, and what a trade of a given size would cost |
| `ratio` | One price divided by another, now and over time |
| `options` | Every expiry at a glance, or the prices, volatility and Greeks for one |
| `odds` | The odds of a price touching a level or ending beyond it, next to what options say |
| `portfolio` | What your own Bybit accounts hold: worth, coins, positions, options, waiting orders and exposure |
| `watch` | Wakes your agent when a price crosses a level, or when the data stops |
| `status` | What's set up, what's failing, and whether the US market is open |

| Source | What it covers | Account |
| --- | --- | --- |
| Bybit | Crypto, stocks, commodities and currencies, plus options and what it costs to borrow | None, except for `portfolio` |
| Hyperliquid | Crypto, both perpetuals and spot. Perpetuals on stocks, commodities, currencies, indices and Treasury yields | None |
| Coinbase | Crypto in dollars | None |
| Deribit | Crypto, both perpetuals and spot. Perpetuals on stocks and commodities, options on crypto, and its volatility indexes | None |
| Alpaca | Any US share or fund, whether or not an exchange above lists it | Free key |
| Polymarket | Odds on prices, and on what the Fed will do | None |
| Kalshi | Odds on prices, and on what the Fed, ECB, Bank of England and Bank of Japan will do | None |
| US Treasury | Official Treasury yields, once each business day | None |
| New York Fed | The Fed's target rate, overnight dollar rates (EFFR and SOFR) and reverse repo, once each business day | None |
| Bank for International Settlements | The main interest rate of nearly 40 central banks, about a week late | None |

Options come from Bybit and Deribit, and odds from Hyperliquid, Polymarket and Kalshi. Decentralized exchanges are next.

## Is it safe?

These promises cover the sources that come with it, not ones you add.

- **It can't trade.** There's no code in it that places an order. It also refuses Alpaca keys for real-money accounts, and Bybit keys that can do more than read.
- **There are no outside packages.** It only uses Python's own code, so there's nobody else's to trust.
- **It stays on your computer.** There's no Studiotrade server and no tracking. It only talks to the sources above.
- **Your account stays private.** Before each read, it asks Bybit what the key can do and whose it is. It doesn't save anything about your account, and it never repeats Bybit's own error messages, because they can contain your account number. The answer does stay in your agent's chat.
- **Your agent could open the settings file.** It runs as you, so nothing stops it. The skill tells it not to, and a read-only key limits the harm.
- **You can add your own sources.** Those run with full access to your computer, including your keys, so only add code you've read.

## What to watch out for

- Exchanges don't always say which company or coin a market follows. When only the ticker matches, the answer says `ticker_only`. If the price is far from the others, you'll get a warning.
- A small coin can have the same ticker as a US company, such as `F` or `T`. For well-known companies, it asks which one you mean. For the rest, it can only check if you have an Alpaca key, and says so if it couldn't. The biggest coins, such as `BTC` and `ETH`, always mean the coin.
- Options on crypto exchanges aren't the same contracts as the ones on CME or US stock exchanges. On Bybit, one contract covers one coin or one share and pays out in USDT. Its Tesla options are options on Bybit's Tesla perpetual, and the perpetual can drift from the real share. Deribit has two kinds of Bitcoin option, and one is priced and paid in bitcoin. Every answer states these terms.
- A free Alpaca key gets live trades from one small exchange, IEX, and the whole US market 15 minutes late. A share's price is whichever traded last, and the answer says which. Its history is the whole market, so it stops 15 minutes ago.
- Venues price things in dollars, USDT or USDC. USDT is usually worth slightly less than a dollar, so comparisons use its price from the last minute. USDC is counted as one dollar.
- Bybit blocks people in the US and mainland China. Hyperliquid's and Deribit's terms restrict people in the US. Polymarket restricts people in a number of countries. Coinbase works in the US.
- It's new. If a number looks wrong, please [open an issue](https://github.com/studiotrade/studiotrade-agent-terminal/issues).

This is a tool for looking things up. It isn't financial advice.

## License

[MIT](LICENSE). Use it, change it and share it, as long as you keep the copyright notice.

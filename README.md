# LNG Scheduler & Trading Desk

A simulator of an LNG trading desk's physical book. It runs a contract programme from March to June 2025 with a fleet of seven carriers. Every morning it re-plans which carrier lifts which cargo, where the cargo goes and by which sea lane, and whether a ship that is free can trade a spot cargo before its next contract. Every decision is priced the way a trading house would price it: on the **forward curve known on the decision date**, against **market netbacks**, with the **risk** the book carries until delivery. It then replays what the market actually did.

**Live demo:** [project-lng.streamlit.app](https://project-lng.streamlit.app/)

Decision date **1 March 2025**. The prices are real ICE/NYMEX settlements for JKM, TTF, Henry Hub and Brent. The Red Sea is closed in the base case, so Qatar → Europe sails round the Cape.

## What the desk sees

| Page | Question it answers |
|---|---|
| **Fleet Map** | Where is each ship on day *n*, what is it doing, how much LNG is on board, and what is the book worth that day (realized vs unrealized, marked to market)? |
| **Contract Book — P&L** | Which vessel lifts which contract, and where does the margin really come from? |
| **Spot Desk** | Which spot cargoes fit between two contracts, what did they add to the whole book, and did they make money? |
| **Risk** | Which exposure is the book running (by index × contract month), what can it lose (VaR), and what explains decision vs realized? |
| **Disruption Scenarios** | What does a delayed ship, a terminal outage or a chokepoint closure cost, after re-scheduling the fleet? |
| **Fleet Management** | Add a vessel to the session; every page re-optimizes with it. |

## Results on the base case

The contract programme (`data/cargoes.py`) is an annual delivery programme seen on 1 March. It has 12 cargoes from March to June:

- The Qatari term programme at Ras Laffan is the backbone: monthly oil-indexed sales to Kuwait, monthly TTF-linked sales to Zeebrugge, and open equity cargoes.
- Two US cargoes are under contract at Sabine Pass in March. After that, the US ships work the spot market.

The fleet has 7 ships: 2 Q-Flex, 1 Q-Max, 2 TFDE and 2 MEGI.

- **About 55% contract, 45% spot, across five routes.** Every one of the 12 contracts is lifted, and the desk fits 10 spot trades around them: US cargoes to Japan, India and Italy, and Qatari cargoes to India and Japan. Five of them sit between two contracts:
  - On 2 March, VESSEL-TFDE-01 runs a short Ras Laffan → Dahej cargo (3 days each way). It then takes a Ras Laffan → Japan cargo and a US → India cargo, and is back at Ras Laffan for LNG-C12 in June.
  - On 12 March, VESSEL-MEGI-02 is idle in Japan. It takes a Qatari cargo to India that loses money on its own (−$0.10M). The trade still adds +$0.79M to the book: the ship ends next to Ras Laffan, ready for LNG-C07, instead of ballasting there empty.
  - VESSEL-QF-02 opens with a US → Japan cargo before LNG-C09.
- **Market depth.** Spot DES cargoes are sold through buyers' tenders, so the desk takes at most one spot cargo per terminal and delivery month. That keeps it from piling every ship into the best arbitrage of the day, and spreads the book across markets.
- **Value of the spot desk: +$9.0M realized.** Contracts plus spot realized $105.2M. The same programme with no spot trading realized $96.2M. The spot voyages made +$9.7M to delivery, against +$13.5M expected at dispatch. The path was rough: of the 6 trades settled within the 90 days, 5 lost money as JKM fell in April, and the June deliveries made it back. The desk carried that exposure unhedged.
- **Contract P&L: $95.5M realized** ($124.5M expected at decision). Realized sales $456.3M − purchases $345.2M − shipping $15.6M.
- **Where it comes from: the purchases, not the sales.** At decision prices, the P&L splits into two parts that add up to it:
  - **bought below market, +$191.4M**: the supply contracts (HH-indexed US SPA, oil-indexed Qatari supply) cost less than the market FOB price;
  - **sold vs market, −$67.0M**: the sales and voyages bring in less than reselling FOB at the market. Almost all of it is the four Al-Zour cargoes, committed oil-indexed sales to Kuwait priced well below the gas market in 2025.

  This is a performance analysis, not a second result. It avoids the classic error of calling a cheap SPA "trading P&L".
- **Destination optionality:** LNG-C02 is a US FOB cargo that is free to go to Japan or to Europe. Its intrinsic value is $16.6M and its option value is $17.5M, so keeping the choice open until it loads is worth **$0.85M**.
- **Risk:** the 10-day 95% VaR is **$31.8M**, from historical simulation on the daily moves before the decision date. Over the delivery period the contract book realized −$28.9M against plan, as JKM and TTF fell through the spring. The book carried that exposure unhedged.
- **Disruptions** (the impact on book value after the fleet is re-planned on day 0):

  | Scenario | Book impact |
  |---|---|
  | Strait of Hormuz closed | −$140.6M (6 Qatari cargoes can't leave) |
  | Panama Canal closed | −$26.4M (LNG-C05 can no longer reach Japan by its window) |
  | Ras Laffan offline 1–5 March | −$23.1M (LNG-C01's laycan is lost) |
  | VESSEL-TFDE-02 delayed 72 hours | $0: the re-plan swaps ships and absorbs it |
  | Red Sea reopens | +$0.13M: LNG-C01's Q-Flex switches to Suez. It still waits at anchor for its fixed window, but it buys all its propulsion fuel (it reliquefies its boil-off), so 5,000 fewer miles outweigh the toll |

## How it works

**Prices with no look-ahead.** Only front-month continuous series are publicly available, because expired monthly contracts aren't. So the price of contract month *M* is read from the front-month series on the dates when *M* was the prompt contract, following each exchange's expiry rule:

- HH: 3 business days before the month
- TTF: 2 business days before the month
- JKM: the 15th of the month before
- Brent: the last business day two months before

Every price carries a status:

- *settled*: the contract has expired
- *forward*: the contract is traded on the decision date
- *averaging*: an oil average that has started
- *extrapolated*: beyond the prompt contract, so the curve is held flat

A self-test corrupts every price after the decision date and checks that no decision changes.

**Contract formulas.**

- US FOB purchase: 115% × HH of the loading month + $3.00.
- Qatari purchase: 11.5% × Brent, 3-month average before loading.
- Committed sales:
  - TTF − $0.40 for Zeebrugge
  - JKM for Futtsu
  - 12.2% × Brent + $0.30 for Kuwait, an oil-indexed market with no hub
- Open cargoes are sold at the destination hub's prompt contract on arrival. Each terminal is mapped to its own market: Kuwait is never priced at JKM.

**Markets.** Japan (JKM), NW Europe (TTF − $0.40), Italy (TTF − $0.20: the PSV premium net of Italian regas and entry) and West India (JKM − $0.30, the West India Marker discount). Kuwait is oil-indexed and has no hub.

**Market FOB = netback.** A reference 174k m³ two-stroke ship sails a round voyage to the natural outlet: Sabine Pass → Rotterdam, Ras Laffan → Japan. The cost counts hire, fuel, canals, port calls and boil-off. The netback gives the price of a spot FOB cargo, so there is no free arbitrage. It is also the benchmark for valuing the supply contracts.

**Voyage model** (`core/voyage.py`), shared by contracts, spot, map, Gantt and risk:

- The ship leaves its ballast position just in time for its laycan.
- Laycans and delivery windows are hard constraints. A ship that arrives early waits at anchor, with reduced boil-off.
- Boil-off is handled by vessel class. Dual-fuel engines (TFDE, steam, MEGI) burn it as fuel first, and VLSFO tops up the shortfall. Q-Flex and Q-Max, built with fuel-oil diesels, reliquefy it back into the tanks, which costs generator fuel. MEGI ships reliquefy part of their surplus. The rest is flared in the gas combustion unit.
- Canal tolls and delays are included. A Q-Max can't transit Panama.
- Terminal outages are modelled as berth closures.
- Hire is an opportunity cost at the 2025 spot charter rate of each class: about $25k/day for a 174k two-stroke ship, per Clarksons and Riviera, and a few thousand dollars a day for a steam turbine, which trades near scrap value.
- Every open sea lane is priced, and the most profitable one is kept.

**Scheduling.** Each ship gets a chain of contracts: it lifts one, discharges it, ballasts to the next laycan, and so on (`core/optimizer.py`). The chains of each ship are built by memoized search. A set-partitioning MILP in PuLP/CBC then picks one chain per ship so that each contract is lifted at most once, and maximizes the margin. A contract left unlifted costs non-delivery damages of $3/mmBtu. The self-test checks the result against brute force.

**The daily desk** (`core/desk.py`) runs that MILP every morning of the backtest, with that day's prices only:

- A ship that is free also gets offered spot cargoes: any loading terminal to any hub, bought at the market FOB.
- A spot offer competes inside the same MILP, followed by whatever chain of contracts the ship can still make from where the cargo is discharged. A ship can therefore trade spot and come back for its next contract, or hand that contract to another ship.
- A spot trade is taken if it adds at least $0.10/mmBtu to the **whole book**, after those knock-on effects. That is the risk premium for carrying an open price.
- A contract is fixed when its ballast leg starts. That is also when an open cargo's destination is chosen, at that day's prices.

**Destination option.** Monte Carlo with 20k antithetic paths on correlated JKM/TTF forwards, treated as martingales. The volatility and correlation are estimated on the 180 days before the decision date. The self-test checks that a forward with zero volatility has zero time value, and that lower correlation means a higher option value.

**Risk.** Each price leg gives its exposure as index × contract month × volume: long on sales, short on purchases. The VaR is historical simulation on daily front-month moves before the decision date, with contract roll days excluded. Expected shortfall and stress tests are reported alongside. The attribution splits decision → realized into a sale-price effect and a purchase-price effect.

## Architecture

The code is layered `config → data → core → ui`. A lower layer never imports a higher one.

- `config.py` holds every parameter, with its source: vessel classes, charter rates, VLSFO, canals, the hub mapping per terminal, supply contracts, VaR and Monte Carlo settings.
- `data/` holds terminals, vessels, contract cargoes, chokepoints and `market_history.csv`.
- `core/` holds the logic:
  - `routing`: sea lanes and closures
  - `market`: settlements, contract expiry, the forward read
  - `pricing`: contract formulas
  - `physics`: boil-off, fuel, ETA
  - `voyage`: the voyage model
  - `netback`
  - `mtm`: daily mark-to-market, realized vs unrealized
  - `pnl`
  - `optimizer`: contract chains per ship and the set-partitioning MILP
  - `spot`: spot offers to a free ship and the spot blotter
  - `desk`: the daily re-plan of contracts and spot together
  - `risk`
  - `optionality`
  - `disruption`
- `ui/` holds the Streamlit pages. `ui/book.py` runs the desk once and caches it, so every page shows the same numbers. It also runs the contract programme without spot, as a benchmark.

Each `core/` module ends with a self-test (`python core/<module>.py`) that asserts its economics: no look-ahead, MILP = brute force, symmetric lanes, martingale check, and so on.

## Limitations and next steps

- **Hedging.** The book carries its JKM/TTF exposure unhedged. The next step is to hedge each cargo with futures when it is fixed, then report hedged and unhedged P&L.
- The forward beyond the prompt month is held flat, because historical curves aren't public. With a curve vendor, `market.contract_price` would read the real strip.
- The VaR moves every contract month of an index by the front-month change, a parallel shift. That approximation is standard without a full forward curve.
- Weather delays are a deterministic draw per lane, and the charter market is a flat rate for each class.

## Run locally

```
python -m venv venv
venv\Scripts\activate          # Windows
pip install -r requirements.txt
streamlit run app.py
```

Prices come from `data/market_history.csv`, which is committed, so the app runs offline and gives the same results on every run. `python core/market.py --refresh` re-downloads the daily settlements from Yahoo Finance's public chart endpoint and needs no API key.

**Stack:** Python · Streamlit · Plotly · pandas · PuLP (CBC)

## Project context

Portfolio project built while completing an engineering degree at CentraleSupélec (graduating August 2027), alongside a work-study program (alternance) in LNG electrical engineering at Technip Energies.

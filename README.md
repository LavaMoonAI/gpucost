# gpucost

What does one million output tokens cost on your own GPUs, and how busy is your fleet really?

`gpucost` answers that in your terminal. It is the math behind the [LavaMoon](https://lavamoonai.com) newsletter, with no dependencies.

```
$ gpucost --price 4.50 --gpus 2 --tps 1800 --util 40%
Cost per 1M output tokens: $3.47
  replica: 2 GPU x $4.50/hr = $9.00/hr
  useful output: 2,592,000 tokens/hr (1,800 tok/s at 40% utilization)

Any API priced above $3.47 per 1M output tokens costs more than this setup.
```

Don't know your utilization? Give it your hourly traffic:

```
$ gpucost --gpu H100 --gpus 2 --tps 1800 --hourly examples/average-day.csv
Fleet utilization: 28.4%  (the number to put into the cost formula)
  allocation: 88.9%  serving replica-hours / paid replica-hours
  serving:    31.9%  traffic / capacity of the serving replicas
GPU cost for 24 hours: $1,944
Cost per 1M output tokens: $4.89  ($1.74 if the fleet ran at 80%)
```

Prefer a web page? The same math runs in your browser at [lavamoonai.com](https://lavamoonai.com/tools/cost-per-token-calculator.html).

## Install

Python 3.10 or newer, no dependencies.

```
git clone https://github.com/LavaMoonAI/gpucost.git
cd gpucost
pip install .
```

Or run it without installing: `python -m gpucost --price 4.50 --gpus 2 --tps 1800 --util 80%`.

## Options

| Option | Meaning |
|---|---|
| `--price` | USD per GPU-hour. Required unless you pass `--gpu`. |
| `--gpu` | `H100`, `H200`, `B200`, `A100` or `L40S`: fills in a default price (see below). `--price` overrides it. |
| `--gpus` | GPUs per replica, default 1 |
| `--tps` | output tokens/sec one replica sustains at your latency target (required). Use a measured number, not the peak benchmark. |
| `--util` | average utilization over a week, as `60%` or `0.6`. Default 100%. |
| `--monthly-tokens` | output tokens per month, to estimate the monthly bill |
| `--hourly FILE` | hourly traffic, one line per hour (`-` reads stdin). Switches to the utilization report. |
| `--paid`, `--serving` | replicas paid for and serving traffic, when `--hourly` lines hold only tokens/sec |
| `--json` | machine-readable output, for scripts and dashboards |

### The hourly file

One line per hour. Each line is that hour's average output tokens per second across the fleet, or three numbers: `tokens_per_sec,paid,serving`. Blank lines, `#` comments and a header line are skipped, so a CSV export from your metrics works as is. See [`examples/average-day.csv`](examples/average-day.csv).

- **Allocation utilization**: serving replica-hours ÷ paid replica-hours. Spares, warm standbys and replicas still loading pull it down.
- **Serving utilization**: traffic ÷ capacity of the replicas that are serving.
- **Fleet utilization**: traffic ÷ capacity you pay for. This is the one that belongs in the cost formula.

### Default GPU prices

`--gpu` uses listed on-demand prices read in December 2026, set near the middle of the cheaper clouds: H100 $4.50, H200 $4.65, B200 $8.35, A100 $2.70, L40S $1.09 per GPU-hour. The big clouds charge far more for the same GPU (an H100 lists at about $11 to $12 an hour on Google Cloud and Azure on-demand), so pass `--price` with your own rate whenever you have one. The [GPU price guide](https://lavamoonai.com/guides/gpu-cloud-prices.html) has every provider with sources.

## The formula

```
cost per 1M output tokens = price per GPU-hour x GPUs per replica
                            / (tokens/sec x 3600 x utilization) x 1,000,000
```

All cost is charged to output tokens. Long prompts are not free: they show up as lower output tokens per second, so measure `--tps` on your real traffic.

## Tests

```
python -m unittest discover -s tests
```

The tests reproduce the worked examples in LavaMoon #1 (cost per token) and #2 (a fleet that looks busy and runs at 28.4%).

## Want more?

- [GPU Inference Cost & Utilization Calculator](https://lavamoonai.com/tools/inference-cost-calculator.html): the full Excel model, with which lever to pull first priced and ranked, fleet sizing for your peak, what autoscaling and batch fill save per year, MFU and MBU, and worked H100 vs A100 scenarios.
- [LLM Training & Fine-Tuning Cost Planner](https://lavamoonai.com/tools/training-cost-planner.html): GPU-hours, days, memory fit and cost for pretraining, full SFT, LoRA and QLoRA.
- [LavaMoon newsletter](https://lavamoon.substack.com): LavaMoon is a weekly newsletter on how AI systems are trained, served, and paid for, for the engineers who build them and the people who budget for them. Subscribers get 30% off the tools.

Issues and pull requests are welcome.

## License

MIT. Made by [LavaMoon](https://lavamoonai.com).

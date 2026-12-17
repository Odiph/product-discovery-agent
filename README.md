<h1 align="center"><img src="docs/images/arcade/hero.svg" alt="Product Discovery Agent" width="100%"></h1>

<p align="center"><b>Your discovery process, run by an agent:</b> prep before each customer interview,
the right follow-up question during it, and one opportunity solution tree after it.</p>

<p align="center">Free and open source (MIT). Windows, and macOS (experimental).</p>

<p align="center"><img src="docs/images/overlay.gif" alt="During the call, the coach suggests a follow-up question" width="100%"></p>

<h2><img src="docs/images/arcade/h-what-it-does.svg" alt="What it does" width="100%"></h2>

<p align="center"><img src="docs/images/arcade/levels.svg" alt="Level 1, before the call. Level 2, during it. Level 3, after it." width="100%"></p>

- **Before:** what you still don't know, with a question for each.
- **During:** the next question and the follow-up worth asking, without leading the customer.
- **After:** claims from every interview, built into one opportunity tree.

![The opportunity tree in the hub](docs/images/tree.gif)

<h2><img src="docs/images/arcade/h-install.svg" alt="Install" width="100%"></h2>

Windows, Python 3.12 ([macOS steps](docs/GUIDE.md#macos)):

```
git clone https://github.com/Odiph/product-discovery-agent C:\src\pda
cd C:\src\pda
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m app setup
```

<h2><img src="docs/images/arcade/h-use.svg" alt="Use it" width="100%"></h2>

Add `SONIOX_API_KEY` and `ANTHROPIC_API_KEY` to `.env`, open the overlay from the
desktop icon, and hold **● HOLD TO START**. Try `.venv\Scripts\python.exe -m app demo --yes`
first: 12 invented interviews, no keys needed. You pay only for your own API usage.

<h2><img src="docs/images/arcade/h-privacy.svg" alt="Privacy" width="100%"></h2>

Get consent before you record. Audio goes to Soniox, text to Anthropic or your own
model; everything else stays on your machine.

[The full guide](docs/GUIDE.md) · [Claude Code plugin](docs/GUIDE.md#another-repository-the-discovery-claude-code-plugin) · [Version 0](docs/version-0.md) · [Security](SECURITY.md) · [MIT](LICENSE)

<p align="center"><a href="https://github.com/Odiph/product-discovery-agent/stargazers"><img src="docs/images/arcade/footer.svg" alt="Game over? Star the repo to continue" width="100%"></a></p>

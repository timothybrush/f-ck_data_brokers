# f*ck data brokers.

I am fed up with what everyone is put through, so I built this. It writes to the data brokers and tells them to delete you. It is free, it runs on your computer, and it sends from your own email.

- [Get it on GitHub](https://github.com/gary23w/f-ck_data_brokers)
- [How to install](https://databrokers.dev/#install)
- [Premium (set and forget)](https://agent.garrettstimpson.ca/remove?utm_source=databrokers.dev&utm_medium=site&utm_content=hero_premium)

You need Python 3.8 or newer

```
pip install fuck-data-brokers
fuck-data-brokers
```

## Opting out does not feed them

Everyone thinks it: "if I write to a data broker, I just gave them my data." No. It's pretty simple.

### You opt out

Your letter goes to a data broker, not some random person off the street. ALL of them are registered with a government as data brokers. They already sell people for a living.

### They get it and delete you

Your name and email tell them who to delete. The request is not theirs to sell. [California says so](https://www.law.cornell.edu/regulations/california/11-CCR-7101) and so does [GDPR](https://gdpr-info.eu/art-5-gdpr/).

### The cycle resets

Six months after they say "deleted" or "nothing found", the tool can write to them again. So say the myth is true and they kept your first letter. Now they are being told to delete that too....

[Data brokers debunked: where they came from](https://databrokers.dev/data-brokers-debunked)

## Why this exists

**[gary23w](https://github.com/gary23w)** Maintainer. Also built [Agent Garrett](https://agent.garrettstimpson.ca/remove).

I remove people's data from data brokers. It is one of my main part-time jobs, and it has been a wild ride.

All I want to do is help people. In the world of AI, that has become next to impossible. From where I sit, data brokers have ramped up production almost 1000x since GPT-4 came out. Every scraper got smarter, every profile got fatter, and every "people search" site got a hundred cousins.

Then it hit me: I do not have a trillion dollars. By my rough estimate that is what it would cost in compute to clean up everyone's data for them, properly and automatically. I cannot do it for everyone.

I am fed up with what everyone is put through. So here is my response: **f*ck_data_brokers.py**

## What the tool does

Data brokers are companies you have never heard of. They collect your name, your address, your phone number, your relatives and your habits, without asking. They sell all of it to anyone with a credit card. Then they write "we value your privacy" at the bottom of the page and expect you to keep a straight face.

This gets the list of them and writes each one a real legal letter in your name, quoting the law where you live. You send it from your own free mailbox. When they write back, it tells you which excuse it is and what to answer. When they go quiet, it chases them.

The tool is rude about data brokers. The letters are not.

### What it will never do

- Send your street address, your birthday or your ID.
- Click a link in a broker's email.
- Upload your details anywhere. Brokers only get the letter you send.
- Tell you that you are deleted when all it knows is that a letter was sent.

## Install it

You need Python 3.8 or newer ([free from python.org](https://www.python.org/downloads/)) and an email address. That is all.

### With pip

```
pip install fuck-data-brokers
fuck-data-brokers
```

### Or from the ZIP

On GitHub, press the green **Code** button, then **Download ZIP**. Unzip it, open a terminal in that folder and run:

```
python fuck_data_brokers.py
```

### Then follow the menu

1. Enter your name, your email and where you live.
2. Get the list of data brokers.
3. Write the letters. It does 20 at a time.
4. Send them.
5. When a broker answers, paste in the reply and it writes your answer. Or run `inbox` and it reads the replies in your own mailbox.
6. Every so often, pick **Chase the quiet ones**. They will be quiet. They are counting on you giving up.

To run it on a schedule, use the `auto` command. It does everything that doesn't need a decision from you. Add `--send` and it also sends. Add `--inbox` and it also reads the replies.

### More it can do

- **One review, one send.** `optout-all` lists the brokers with documented coverage where you live. You review the list once, then send. Sellers of work contacts are left out unless you want them.
- **Only the ones you pick.** `letters --type people-search` writes to one type of company. `types` shows them all. `skip` leaves a company out.
- **A separate address.** It can send through SimpleLogin with one alias per broker, and it reads what comes back through the alias.
- **Your phone company.** In the US and Canada, `telecom` tells it to stop selling, sharing and marketing with your data.
- **Leaked passwords.** `password` checks whether one of yours is in a known leak. Only 5 characters of its fingerprint leave your computer.
- **More free steps.** `more` lists the do-not-call and do-not-mail lists and other free steps where you live.

Use it with an AI assistant

The tool is also an MCP server. Add this to your assistant's MCP settings, with the real path to the file:

```
{
  "mcpServers": {
    "fuck_data_brokers": {
      "command": "python",
      "args": ["/path/to/fuck_data_brokers.py", "mcp"]
    }
  }
}
```

Then say: "Use fuck_data_brokers to get me deleted from data brokers." They used AI to build a file on you. Use AI to make them delete it.

## What their replies mean

| They say | It means | The tool does |
| --- | --- | --- |
| "Your data has been deleted" | They say it is done | Closes the request |
| "We found no records" | They hold nothing on you | Closes the request |
| "We received your request" | A robot said hello | Keeps the clock running |
| "Please send your ID" | A seller of personal data wants more personal data | Writes a refusal |
| "Use our form" | They would rather you do their paperwork | Puts it on your forms page |
| "Click this link to confirm" | Maybe real, maybe not | Tells you to check where the link goes; never clicks it |
| "We need more details" | Same trick, different wording | Writes a refusal |
| "We cannot process this" | They refused and hoped you would go away | Writes one answer, then a final notice |

A broker that refuses twice gets a final notice with seven days to act. After that, the tool shows you which regulator takes complaints where you live, if there is one.

## Opting out of Spokeo, Whitepages and other people-search sites

Spokeo, FastPeopleSearch, TruePeopleSearch, Whitepages, BeenVerified and more are on the list. If a site insists on its own opt-out form, you get a link to the form and the text to paste in.

Here is who runs some of them:

- **Spokeo** Spokeo, Inc. Also FreePeopleDirectory, ThatsThem, AnyWho and PeopleWin.
- **FastPeopleSearch** Mississippi Tornado Alley, LLC. Also SearchPeopleFree, PeopleSearchNow, USA-People-Search, USPhoneBook, FastBackgroundCheck and four more.
- **TruePeopleSearch** Free Data Services, LLC.
- **BeenVerified** BeenVerified, LLC. Also PeopleLooker, PeopleSmart, NeighborWho, NumberGuru and Ownerly.
- **Intelius** Intelius, LLC. Also US Search, PeopleFinder.com, PeopleFind and more.
- **Instant Checkmate** Instant Checkmate LLC. Also FreePeople-Search and CellPhoneDirectory.
- **TruthFinder** TruthFinder, LLC.
- **PeopleFinders** Peoplefinders, LLC.
- **Whitepages** Whitepages, Inc.
- **MyLife** Insightbridge LLC.
- **Nuwber** Nuwber Inc.
- **PeekYou** PeekYou LLC.

Acxiom, Epsilon, Experian, TransUnion, LexisNexis and ZoomInfo are on the list too. If one is missing, [report it on GitHub](https://github.com/gary23w/f-ck_data_brokers/issues/new/choose).

## Where it works

You pick where you live during setup. That decides which brokers you write to and which law the letter quotes.

Places where the letter quotes a local law

- California
- New Jersey
- Virginia
- Minnesota
- Nebraska
- New Hampshire
- Oregon
- Delaware
- Montana
- Iowa
- Texas
- Utah
- Indiana
- Kentucky
- Maryland
- Rhode Island
- Colorado
- Connecticut
- Tennessee
- Oklahoma
- Any other US state
- Canada
- Quebec
- The rest of the European Union, Norway, Iceland and Liechtenstein
- Spain
- Austria
- Germany
- Netherlands
- Sweden
- France
- Belgium
- Portugal
- United Kingdom
- Brazil
- Australia
- New Zealand
- Switzerland
- Mexico
- South Africa
- Japan
- Chile
- Argentina
- Colombia
- Ecuador
- Peru
- Uruguay
- Israel
- Türkiye
- South Korea
- Singapore
- Mainland China
- Macao
- Hong Kong
- Taiwan
- Thailand
- Vietnam
- Philippines
- Albania
- Bosnia and Herzegovina
- Kosovo
- Montenegro
- North Macedonia
- Serbia
- Ukraine
- Moldova
- Costa Rica
- El Salvador
- Nicaragua
- Panama
- Dominican Republic
- Jamaica
- Barbados
- The Bahamas

In California, use the state's own free service too: [DROP](https://privacy.ca.gov/drop/). One request there reaches every broker registered in California.

Anywhere else, the letter makes a general request under the broker's own privacy policy. India moves to its own law on 13 May 2027, and Paraguay when Law 7593/2025 takes effect.

[Laws and regulators by place, on GitHub](https://github.com/gary23w/f-ck_data_brokers#where-it-works)

### Guides in your language

[Español](https://github.com/gary23w/f-ck_data_brokers/wiki/Spanish) · [Français](https://github.com/gary23w/f-ck_data_brokers/wiki/French) · [Deutsch](https://github.com/gary23w/f-ck_data_brokers/wiki/German) · [Português](https://github.com/gary23w/f-ck_data_brokers/wiki/Portuguese) · [简体中文](https://github.com/gary23w/f-ck_data_brokers/wiki/Chinese-Simplified) · [繁體中文](https://github.com/gary23w/f-ck_data_brokers/wiki/Chinese-Traditional)

The program is in English, and so are most letters. German-speaking brokers can get theirs in German. In Türkiye the letter is in Turkish and English. In mainland China, Hong Kong, Macao and Taiwan it is in Chinese and English.

## Questions people ask

### What are data brokers?

Companies you have never heard of that collect your name, your address, your phone number, your relatives and your habits, then sell them. More than 700 of them are on government registries in California, Oregon and Texas.

### How do I remove my personal information from the internet for free?

Start with the data brokers. They are the ones selling it. Run this, send the letters, answer what comes back. You need Python and an email address.

### How do I opt out of Spokeo, FastPeopleSearch or TruePeopleSearch?

All three are on the list. They get a letter like everyone else. If one insists on its own form, you get the link and what to paste. [See the people-search sites](https://databrokers.dev/#opt-out).

### Is there a free alternative to DeleteMe or Incogni?

This one. The catch is that you run it yourself. If you want it done for you, that is [Agent Garrett](https://agent.garrettstimpson.ca/remove?utm_source=databrokers.dev&utm_medium=site&utm_content=faq_premium).

### Where can I find a list of data brokers?

California, Oregon and Texas make them register. I pull those together, add the ones people report with evidence, and [the whole list is on GitHub](https://github.com/gary23w/f-ck_data_brokers/tree/main/src/fuck_data_brokers/data).

### Do I have to send my ID to opt out?

The tool will never send it. They sell personal data. They are not getting more of it from you.

## Don't want to run it yourself?

This tool is free and always will be. It is also work: their excuses, their forms, their silence, and then they collect you again.

[Agent Garrett](https://agent.garrettstimpson.ca/remove?utm_source=databrokers.dev&utm_medium=site&utm_content=platinum_premium) is the service I built to do all of it for you. Set it and forget it (you can do it for free with this tool if you cannot afford the subscription!).

- [Premium (set and forget)](https://agent.garrettstimpson.ca/remove?utm_source=databrokers.dev&utm_medium=site&utm_content=platinum_premium)
- [Star the free tool on GitHub](https://github.com/gary23w/f-ck_data_brokers)

By using the free tool you accept the [policy](https://github.com/gary23w/f-ck_data_brokers/blob/main/policy.md): you send the letters and you are responsible for them. The people who make this tool are not responsible for how anyone uses it.

## Join the community

### Our Discord

If any of this interests you, come and join us. Ask a question, tell us how a broker answered you, or just say hi.

### MeshTor OS

[MeshTor OS](https://github.com/gary23w/meshtor) is our community operating system. Start it from a USB drive, then browse, chat and host your own Internet over Tor. It is free and open source, like this tool.

### Want to help build them?

Everyone is welcome to contribute, and it does not have to be code. Report a broker we missed, try MeshTor OS and tell us what broke, or open a pull request on either one.

- [Join the Discord](https://agent.garrettstimpson.ca/discord)
- [Get MeshTor OS](https://github.com/gary23w/meshtor)
- [Contribute](https://github.com/gary23w/f-ck_data_brokers#contributing)

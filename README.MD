# Hypixel SkyBlock Level Checker (Hypixel API)

An interactive Python script that fetches **SkyBlock levels** for players or entire **guilds** using the **Hypixel API**.

It supports:
- Single players (manual input or `.txt` file)
- Entire guilds (by name, ID, or by a player’s guild)
- Automatic retries on temporary API errors
- CSV export
- Fully interactive, number-based menus (no long CLI flags)

---

## Requirements

- **Python 3.9+**
- Internet connection
- A valid **Hypixel API key**

### Python dependencies
```bash
pip install requests
```

### How to Run

From the directory containing the script:

```bash
python3 code.py
```

The script will prompt you for everything — no arguments needed.

### Getting a **Hypixel API KEY**

1. Go to developer.hypixel.net

2. Sign up for an account or log in

3. Click "**new api key**" and copy the api key

4. Provide the api key when starting the program 

## ⚠️ Do NOT share your API key with anyone
## If anyone else needs to use one, repeat after me:

"Follow steps 1-4 on the documentation and GET ONE YOURSELF"

Thank you 

### Main Menu
When the script starts, you’ll see:
1. Search by single player(s)
2. Search by guild (get SkyBlock levels for guild members)
3. Exit

Enter the corresponding number and press Enter.

## Single Player Mode
Choose how to provide players

1. Use a .txt file in this folder
2. Type/paste IGNs manually

## Using a .txt File

The script scans the current directory for .txt files
You select a file using a numbered list
One IGN per line
Blank lines and lines starting with # are ignored

Example players.txt:
```txt
Charizor234
Technoblade
# Comment lines are ignored
AnotherPlayer
```

## Manual Entry

Paste or type IGNs

Supports:
Space-separated
Comma-separated
One per line

Press Enter on an empty line to finish input

### Guild Mode

Ways to find a guild

1. By guild name (exact match)
2. By guild ID
3. By a player's IGN (find that player's guild)

Once the guild is found:
All guild members are collected
Each member’s SkyBlock profile is checked
Results are written to a CSV file

## 💡 Tip
If you don’t know the guild ID, searching by a player’s IGN is usually the easiest option.

## Profile Selection Modes

When checking SkyBlock profiles, you’ll choose one of the following:

Highest
Selects the profile with the highest SkyBlock level

OR

Last Save
Selects the most recently played profile
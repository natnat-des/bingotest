"""Bingo: registration, card making and a live draw.

Players open the normal link. The host adds ?host=1 and enters the PIN.
A TV or projector can show the draw with ?screen=1.
"""
import base64
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from html import escape

import streamlit as st
from PIL import Image, ImageOps

DB = os.environ.get("BINGO_DB", "bingo.db")
TITLE = "Year End Bingo Bonanza"
OLD_TITLE = "Kawayan Printing Press Bingo Bonanza"
PRICE = 100  # pesos per card
MAX_CARDS = 20  # per registration
REFRESH = 3  # seconds between live updates
FREE = 12  # the middle square
EMPTY_CARD = [0 if i == FREE else None for i in range(25)]
QR_METHODS = ["GCash", "MariBank", "BPI"]
CASH = "Cash"
PRINTED = "Printed cards that we hand out"
DIGITAL = "Digital cards made by the app"
RANDOM = secrets.SystemRandom()

# ---------------------------------------------------------------- games

ROWS = [[r * 5 + c for c in range(5)] for r in range(5)]
COLS = [[r * 5 + c for r in range(5)] for c in range(5)]


def shape(picture):
    """Turn five rows of X and . into a list of squares."""
    return [i for i, mark in enumerate(picture.replace(" ", "")) if mark == "X"]


# (name, how to win, list of winning shapes). An empty list means "any 8 numbers".
GAMES = [
    ("Horizontal line", "Any full row", ROWS),
    ("Vertical line", "Any full column", COLS),
    ("Diagonal line", "Either corner-to-corner line",
     [shape("X.... .X... ..X.. ...X. ....X"), shape("....X ...X. ..X.. .X... X....")]),
    ("Four corners", "All 4 corners", [shape("X...X ..... ..... ..... X...X")]),
    ("First 8", "Any 8 numbers on one card. The free space doesn't count.", []),
    ("Postage stamp", "A 2 by 2 block in any corner",
     [shape("XX... XX... ..... ..... ....."), shape("...XX ...XX ..... ..... ....."),
      shape("..... ..... ..... XX... XX..."), shape("..... ..... ..... ...XX ...XX")]),
    ("Small square", "The 8 squares around the free space",
     [shape("..... .XXX. .X.X. .XXX. .....")]),
    ("Cross", "Middle row and middle column", [shape("..X.. ..X.. XXXXX ..X.. ..X..")]),
    ("Letter X", "Both diagonal lines", [shape("X...X .X.X. ..X.. .X.X. X...X")]),
    ("Letter T", "Top row and middle column", [shape("XXXXX ..X.. ..X.. ..X.. ..X..")]),
    ("Letter L", "First column and bottom row", [shape("X.... X.... X.... X.... XXXXX")]),
    ("Letter H", "Both sides and the middle row", [shape("X...X X...X XXXXX X...X X...X")]),
    ("Letter Z", "Top row, diagonal and bottom row",
     [shape("XXXXX ...X. ..X.. .X... XXXXX")]),
    ("Diamond", "The diamond outline", [shape("..X.. .X.X. X...X .X.X. ..X..")]),
    ("Big frame", "All 16 outside squares", [shape("XXXXX X...X X...X X...X XXXXX")]),
    ("Blackout 1", "Every square on the card", [list(range(25))]),
    ("Blackout 2", "Every square on the card", [list(range(25))]),
]


def card_status(numbers, game, drawn):
    """Return (how many numbers are still needed, squares of the closest shape)."""
    marked = {i for i, n in enumerate(numbers) if i == FREE or n in drawn}
    shapes = GAMES[game][2]
    if not shapes:
        return max(0, 8 - len(marked - {FREE})), []
    best = min(shapes, key=lambda squares: len(set(squares) - marked))
    return len(set(best) - marked), best


def letter(number):
    return "BINGO"[(number - 1) // 15]


def read_ball(text):
    """Read 'B7', 'b-7' or '7'. Return the number, or None if it isn't valid."""
    match = re.fullmatch(r"([BINGO]?)[\s-]*(\d{1,2})", text.strip().upper())
    if not match or not 1 <= int(match[2]) <= 75:
        return None
    number = int(match[2])
    return number if match[1] in ("", letter(number)) else None


# ------------------------------------------------------------ languages

LANGUAGES = {"tl": "Tagalog", "en": "English", "ilo": "Ilocano"}
WORDS = {  # English: (Tagalog, Ilocano). To fix a translation, edit it here.
    "Message from the host":
        ("Mensahe mula sa host",
         "Mensahe manipud iti host"),
    "Watch the live video":
        ("Panoorin ang live video",
         "Buyaen ti live video"),
    "Thank you to our sponsors: {names}":
        ("Maraming salamat sa aming mga sponsor: {names}",
         "Dios ti agngina kadagiti sponsor-mi: {names}"),
    "Last game":
        ("Huling laro",
         "Naudi nga ay-ayam"),
    "The draw hasn't started yet. This page updates by itself.":
        ("Hindi pa nagsisimula ang bunutan. Kusang nag-a-update ang page na ito.",
         "Saan pay a nangrugi ti panagbunot. Automatic a ma-update daytoy a page."),
    "All games are finished. Thank you for playing!":
        ("Tapos na ang lahat ng laro. Salamat sa pagsali!",
         "Nalpasen amin nga ay-ayam. Agyamankami iti pannakipasetyo!"),
    "Waiting for the next game. This page updates by itself.":
        ("Hinihintay ang susunod na laro. Kusang nag-a-update ang page na ito.",
         "Ur-urayen ti sumaruno nga ay-ayam. Automatic a ma-update daytoy a page."),
    "Someone called BINGO! The host is checking.":
        ("May sumigaw ng BINGO! Tinitingnan ng host.",
         "Adda nagpukkaw iti BINGO! Kitkitaen ti host."),
    "{name} called after {n} numbers":
        ("{name}: sumigaw pagkatapos ng {n} numero",
         "{name}: nagpukkaw kalpasan ti {n} a numero"),
    "Numbers drawn: {n}":
        ("Mga nabunot na numero: {n}",
         "Nabunot a numero: {n}"),
    "Cards needing only {n} more: {cards}":
        ("Mga card na {n} na lang ang kulang: {cards}",
         "Dagiti card a {n} laengen ti kurang: {cards}"),
    "Blackout games":
        ("Mga larong blackout",
         "Ay-ayam a blackout"),
    "Consolation games":
        ("Mga larong consolation",
         "Ay-ayam a consolation"),
    "Playing now":
        ("Nilalaro ngayon",
         "Maay-ayam ita"),
    "Finished":
        ("Tapos na",
         "Nalpasen"),
    "Prize: {prize}":
        ("Premyo: {prize}",
         "Premio: {prize}"),
    "to be announced":
        ("iaanunsyo pa",
         "maipakaammonto pay"),
    "{amount} per winner":
        ("{amount} bawat nanalo",
         "{amount} tunggal nangabak"),
    "It's a tie! The host will decide how to share this prize.":
        ("Tabla! Ang host ang magpapasya kung paano hahatiin ang premyo.",
         "Tabla! Ti host ti mangikeddeng no kasano a mabingay ti premio."),
    "Any full row":
        ("Isang buong linyang pahalang",
         "Maysa a napunno a linia a pa-horizontal"),
    "Any full column":
        ("Isang buong linyang patayo",
         "Maysa a napunno a linia a pa-vertical"),
    "Either corner-to-corner line":
        ("Alinmang linyang pahilis mula kanto hanggang kanto",
         "Diagonal a linia manipud suli agingga iti sabali a suli"),
    "All 4 corners":
        ("Lahat ng 4 na kanto",
         "Amin nga 4 a suli"),
    "Any 8 numbers on one card. The free space doesn't count.":
        ("Kahit anong 8 numero sa isang card. Hindi kasama ang free space.",
         "Uray ania a 8 a numero iti maysa a card. Saan a mairaman ti free space."),
    "A 2 by 2 block in any corner":
        ("2 by 2 na kahon sa alinmang kanto",
         "2 by 2 a kahon iti uray ania a suli"),
    "The 8 squares around the free space":
        ("Ang 8 kahon sa paligid ng free space",
         "Ti 8 a kahon iti aglawlaw ti free space"),
    "Middle row and middle column":
        ("Gitnang pahalang at gitnang patayo",
         "Tengnga a pa-horizontal ken tengnga a pa-vertical"),
    "Both diagonal lines":
        ("Parehong linyang pahilis",
         "Dua a diagonal a linia"),
    "Top row and middle column":
        ("Pahalang sa itaas at gitnang patayo",
         "Linia iti ngato ken tengnga a pa-vertical"),
    "First column and bottom row":
        ("Unang patayo at pahalang sa ibaba",
         "Umuna a pa-vertical ken linia iti baba"),
    "Both sides and the middle row":
        ("Dalawang gilid at gitnang pahalang",
         "Dua nga igid ken tengnga a pa-horizontal"),
    "Top row, diagonal and bottom row":
        ("Pahalang sa itaas, pahilis, at pahalang sa ibaba",
         "Linia iti ngato, diagonal, ken linia iti baba"),
    "The diamond outline":
        ("Ang hugis diyamante",
         "Ti sukog ti diamante"),
    "All 16 outside squares":
        ("Lahat ng 16 na kahon sa gilid",
         "Amin a 16 a kahon iti igid"),
    "Every square on the card":
        ("Lahat ng kahon sa card",
         "Amin a kahon iti card"),
    "Registration is closed right now.":
        ("Sarado ngayon ang registration.",
         "Nakaserra ita ti registration."),
    "How many cards?":
        ("Ilang card?",
         "Mano a card?"),
    "Total to pay":
        ("Kabuuang babayaran",
         "Dagup a bayadan"),
    "{amount} per card":
        ("{amount} bawat card",
         "{amount} tunggal card"),
    "How will you pay?":
        ("Paano ka magbabayad?",
         "Kasano ti panagbayadmo?"),
    "1. Register below, then give {total} in cash to the host.":
        ("1. Mag-register sa ibaba, tapos ibigay ang {total} cash sa host.",
         "1. Agregister iti baba, sa ited ti {total} a cash iti host."),
    "1. Send {total} by {method}.":
        ("1. Magpadala ng {total} sa {method}.",
         "1. Ipatulod ti {total} babaen ti {method}."),
    "1. Send {total} by {method} to:":
        ("1. Magpadala ng {total} sa {method} kay:",
         "1. Ipatulod ti {total} babaen ti {method} ken ni:"),
    "On the same phone? Take a screenshot, then upload it in your bank or GCash "
    "app's QR scanner. Check the name before you send.":
        ("Iisang phone lang ang gamit? I-screenshot ang QR, tapos i-upload sa QR "
         "scanner ng bank o GCash app mo. Tingnan ang pangalan bago magpadala.",
         "Isu met laeng a phone ti us-usarem? I-screenshot ti QR, sa i-upload iti QR "
         "scanner ti bank wenno GCash app-mo. Kitaem ti nagan sakbay nga "
         "agipatulodka."),
    "2. Fill this in after you pay:":
        ("2. Sagutan ito pagkatapos magbayad:",
         "2. Sungbatam daytoy kalpasan ti panagbayadmo:"),
    "Your name":
        ("Pangalan mo",
         "Naganmo"),
    "Your mobile number":
        ("Mobile number mo",
         "Mobile number-mo"),
    "{method} reference number":
        ("Reference number ng {method}",
         "Reference number ti {method}"),
    "Only the host sees your mobile number and payment details.":
        ("Host lang ang makakakita ng mobile number at detalye ng bayad mo.",
         "Ti host laeng ti makakita iti mobile number ken detalye ti bayadmo."),
    "Register my cards":
        ("I-register ang cards ko",
         "I-register dagiti card-ko"),
    "Please enter your name.":
        ("Ilagay ang pangalan mo.",
         "Ikabilmo ti naganmo."),
    "Check your mobile number. It should look like 0917 123 4567.":
        ("Tingnan ang mobile number mo. Dapat ganito: 0917 123 4567.",
         "Kitaem ti mobile number-mo. Kastoy koma: 0917 123 4567."),
    "Check the reference number. It's on your payment receipt.":
        ("Tingnan ang reference number. Nasa resibo ito ng bayad mo.",
         "Kitaem ti reference number. Adda dayta iti resibo ti bayadmo."),
    "Sorry, registration has just closed.":
        ("Pasensya na, kakasara lang ng registration.",
         "Pasensia, kaserserra ti registration."),
    "That player code wasn't found. Check it and try again.":
        ("Hindi makita ang player code na iyan. Tingnan at subukan ulit.",
         "Saan a nasarakan dayta a player code. Kitaem ken padasem manen."),
    "Player: {name}":
        ("Manlalaro: {name}",
         "Agay-ayam: {name}"),
    "Player code: {code}":
        ("Player code: {code}",
         "Player code: {code}"),
    "This registration was not accepted. Please message the host.":
        ("Hindi tinanggap ang registration na ito. Mag-message sa host.",
         "Saan a naawat daytoy a registration. Ag-message-ka iti host."),
    "Cards paid: {n}":
        ("Bayad na cards: {n}",
         "Nabayadan a card: {n}"),
    "Card numbers: {numbers}":
        ("Mga numero ng card: {numbers}",
         "Numero dagiti card: {numbers}"),
    "You called BINGO. Please wait for the host.":
        ("Sumigaw ka ng BINGO. Hintayin ang host.",
         "Nagpukkawka iti BINGO. Urayem ti host."),
    "Tap this only when your card has: {game}.":
        ("Pindutin lang ito kapag buo na sa card mo ang: {game}.",
         "Talmegam laeng daytoy no kompleton iti card-mo ti: {game}."),
    "Call BINGO!":
        ("Sumigaw ng BINGO!",
         "Ipukkaw ti BINGO!"),
    "My cards":
        ("Cards ko",
         "Card-ko"),
    "Numbers are marked for you. Outlined squares are what you need.":
        ("Kusang minamarkahan ang mga numero. Ang mga kahong may guhit sa gilid ang "
         "kailangan mo.",
         "Automatic a mamarkaan dagiti numero. Dagiti kahon nga adda linia iti "
         "igidna ti kasapulam."),
    "needs {n} more":
        ("{n} pa ang kulang",
         "{n} pay ti kurang"),
    "Photo of your card":
        ("Litrato ng card mo",
         "Litrato ti card-mo"),
    "Save my card photo":
        ("I-save ang litrato ng card ko",
         "I-save ti litrato ti card-ko"),
    "Choose a photo first.":
        ("Pumili muna ng litrato.",
         "Mangpilika pay iti litrato."),
    "Card photos are locked while a game is being played.":
        ("Naka-lock ang mga litrato habang may laro.",
         "Naka-lock dagiti litrato bayat ti ay-ayam."),
    "One photo per card. Cards: {qty}, photos already here: {have}.":
        ("Isang litrato bawat card. Cards: {qty}, litratong nandito na: {have}.",
         "Maysa a litrato tunggal card. Cards: {qty}, litrato nga addan ditoy: "
         "{have}."),
    "One of the photos couldn't be opened. Try a screenshot of it.":
        ("May litratong hindi mabuksan. Subukan ang screenshot nito.",
         "Adda litrato a saan a malukatan. Padasem ti screenshot-na."),
    "Back to the main page":
        ("Bumalik sa main page",
         "Agsubli iti main page"),
    "Join":
        ("Sumali",
         "Makipaset"),
    "Live draw":
        ("Bunutan",
         "Bunot"),
    "Games":
        ("Mga laro",
         "Ay-ayam"),
    "Your player code":
        ("Player code mo",
         "Player code-mo"),
    "Show my cards":
        ("Ipakita ang cards ko",
         "Ipakita dagiti card-ko"),
    "{n} games: 2 blackouts and {others} consolation games":
        ("{n} laro: 2 blackout at {others} consolation",
         "{n} nga ay-ayam: 2 a blackout ken {others} a consolation"),
    "Prizes: {prizes}":
        ("Mga premyo: {prizes}",
         "Dagiti premio: {prizes}"),
    "{amount} per card. Pay by {methods}":
        ("{amount} bawat card. Bayad sa {methods}",
         "{amount} tunggal card. Bayad babaen ti {methods}"),
    "Register here: {link}":
        ("Mag-register dito: {link}",
         "Agregister ditoy: {link}"),
    "Winners of {title}":
        ("Mga nanalo sa {title}",
         "Dagiti nangabak iti {title}"),
    "You are registered!":
        ("Registered ka na!",
         "Naka-register-kan!"),
    "Wait for your bingo card.":
        ("Hintayin ang bingo card mo.",
         "Urayem ti bingo card-mo."),
    "You're all set!":
        ("Handa ka na!",
         "Nakasaganakan!"),
    "Your bingo card is ready. Come back here when the game starts.":
        ("Ayos na ang bingo card mo. Bumalik dito kapag nagsimula ang laro.",
         "Nakasaganan ti bingo card-mo. Agsublika ditoy inton mangrugi ti ay-ayam."),
    "REMEMBER YOUR PLAYER CODE":
        ("TANDAAN ANG PLAYER CODE MO",
         "LAGIPEM TI PLAYER CODE-MO"),
    "Take a screenshot now! You need this code to open your page again.":
        ("I-screenshot ito ngayon! Kailangan mo ang code na ito para mabuksan ulit "
         "ang page mo.",
         "I-screenshot-mo daytoy ita! Kasapulam daytoy a code tapno malukatam manen "
         "ti page-mo."),
    "Or copy your own link and send it to yourself:":
        ("O kopyahin ang link mo at i-send sa sarili mo:",
         "Wenno kopiaem ti link-mo ken ipatulodmo iti bagim:"),
    "What to do next":
        ("Ano ang susunod?",
         "Ania ti sumaruno?"),
    "Now":
        ("Ngayon",
         "Ita"),
    "Register":
        ("Mag-register",
         "Agregister"),
    "Payment confirmed":
        ("Kumpirmado na ang bayad mo",
         "Nakompirmaren ti bayadmo"),
    "Give {amount} in cash to the host":
        ("Ibigay ang {amount} cash sa host",
         "Itedmo ti {amount} a cash iti host"),
    "Host checks your payment of {amount}":
        ("Titingnan ng host ang bayad mong {amount}",
         "Kitaen ti host ti bayadmo a {amount}"),
    "Wait for your bingo card from the host":
        ("Hintayin ang bingo card mo mula sa host",
         "Urayem ti bingo card-mo manipud iti host"),
    "Upload a photo of your card, or let the host do it":
        ("I-upload ang litrato ng card mo, o ipagawa sa host",
         "I-upload-mo ti litrato ti card-mo, wenno ipaaramidmo iti host"),
    "Come back to this page when the game starts":
        ("Bumalik sa page na ito kapag nagsimula ang laro",
         "Agsublika iti daytoy a page inton mangrugi ti ay-ayam"),
    "Got your bingo card? Upload its photo here":
        ("Nasa iyo na ang bingo card? I-upload ang litrato dito",
         "Adda kenkan ti bingo card? I-upload-mo ti litratona ditoy"),
    "Can't upload it? Send the photo to the host, who can add it for you.":
        ("Hindi ma-upload? I-send ang litrato sa host at siya na ang maglalagay.",
         "Saan a ma-upload? Ipatulodmo ti litrato iti host ta isu ti mangikabil."),
    "Already registered? Open the {tab} tab and type your player code.":
        ("Naka-register ka na? Buksan ang tab na {tab} at i-type ang player code mo.",
         "Naka-register-kan? Lukatam ti tab a {tab} sa i-type ti player code-mo."),
    "Forgot your code? Ask the host.":
        ("Nakalimutan ang code? Itanong sa host.",
         "Nalipatam ti code? Saludsodem iti host."),
    "Hi {name}! You are registered for {title}.":
        ("Hi {name}! Registered ka na sa {title}.",
         "Hi {name}! Naka-register-kan iti {title}."),
    "Open your page here: {link}":
        ("Buksan ang page mo dito: {link}",
         "Lukatam ti page-mo ditoy: {link}"),
    "BINGO! The host is checking this card.":
        ("BINGO! Tinitingnan ng host ang card na ito.",
         "BINGO! Kitkitaen ti host daytoy a card."),
    "{name} completed it on ball {n}":
        ("{name}: nabuo sa ika-{n} bola",
         "{name}: nakompleto iti maika-{n} a bola"),
    "Almost done! Check the numbers on your card below.":
        ("Malapit na! Tingnan ang mga numero ng card mo sa ibaba.",
         "Dandanin! Kitaem dagiti numero ti card-mo iti baba."),
    "Check that the numbers match your card":
        ("Tingnan kung tama ang mga numero ng card mo",
         "Kitaem no umiso dagiti numero ti card-mo"),
    "Fill in all the empty squares.":
        ("Punan ang lahat ng bakanteng kahon.",
         "Punnuem amin nga awan nagyanna a kahon."),
    "Check the number {number}. Column {letter} only has {low} to {high}.":
        ("Tingnan ang numerong {number}. Ang column {letter} ay {low} hanggang "
         "{high} lang.",
         "Kitaem ti numero a {number}. Ti column {letter} ket {low} agingga iti "
         "{high} laeng."),
    "The number {number} is on the card twice.":
        ("Dalawang beses nakalagay ang numerong {number}.",
         "Mamindua a naikabil ti numero a {number}."),
    "Another card already has these same numbers. Please ask the host.":
        ("May ibang card na na ganito rin ang mga numero. Itanong sa host.",
         "Addan sabali a card a kastoy met laeng dagiti numerona. Saludsodem iti "
         "host."),
    "Card {n} isn't marked for you because its numbers weren't checked. Please mark "
    "your printed card.":
        ("Hindi mamarkahan nang kusa ang card {n} dahil hindi na-check ang mga "
         "numero. Markahan ang printed card mo.",
         "Saan nga automatic a mamarkaan ti card {n} ta saan a na-check dagiti "
         "numerona. Markaam ti printed card-mo."),
    "Check card {n}":
        ("Tingnan ang card {n}",
         "Kitaem ti card {n}"),
    "We read {n} of 24 numbers. Compare each one with the card. Fix any mistakes and "
    "fill in the red squares.":
        ("Nabasa ang {n} sa 24 na numero. Ikumpara ang bawat isa sa card. Itama ang "
         "mali at punan ang mga pulang kahon.",
         "Nabasa ti {n} kadagiti 24 a numero. Idiligmo ti tunggal maysa iti card. "
         "Ilintegmo ti biddut ken punnuem dagiti nalabaga a kahon."),
    "Type the 24 numbers exactly as they are on the card.":
        ("I-type ang 24 na numero, eksaktong kapareho ng nasa card.",
         "I-type-mo dagiti 24 a numero a kas iti adda iti card."),
    "The numbers are correct":
        ("Tama ang mga numero",
         "Umiso dagiti numero"),
    "Remove this card":
        ("Alisin ang card na ito",
         "Ikkaten daytoy a card"),
    "Read the numbers in this photo":
        ("Basahin ang mga numero sa litrato",
         "Basaen dagiti numero iti litrato"),
    "Reading the numbers. This can take a minute.":
        ("Binabasa ang mga numero. Maaaring umabot ng isang minuto.",
         "Basbasaen dagiti numero. Mabalin nga agpaut iti maysa a minuto."),
    "The app reads the numbers and marks them for you during the game. Show the "
    "whole card, close up and without glare.":
        ("Babasahin ng app ang mga numero at kusang mamarkahan habang naglalaro. "
         "Dapat kita ang buong card, malapit at walang silaw.",
         "Basaen ti app dagiti numero ken automatic a markaanna bayat ti ay-ayam. "
         "Masapul a makita ti intero a card, asideg ken awan ti silapna."),
    "No photo? Type the numbers":
        ("Walang litrato? I-type ang mga numero",
         "Awan ti litrato? I-type dagiti numero"),
    "Change the numbers":
        ("Palitan ang mga numero",
         "Baliwan dagiti numero"),
}


def t(text, lang=None, **values):
    """Translate a player message into the language this visitor chose."""
    lang = lang or st.session_state.get("lang", "tl")
    if lang != "en":
        text = WORDS[text][0 if lang == "tl" else 1]
    return text.format(**values)


def read_language():
    wanted = st.query_params.get("lang", "tl")
    st.session_state.lang = wanted if wanted in LANGUAGES else "tl"


def language_picker():
    now = st.session_state.lang
    picked = st.segmented_control("Language", list(LANGUAGES), default=now,
                                  format_func=LANGUAGES.get, key=f"pick_{now}",
                                  label_visibility="collapsed")
    if picked and picked != now:
        st.query_params["lang"] = picked
        st.rerun()


# ------------------------------------------------------------- database

TABLES = {
    "settings": "key TEXT PRIMARY KEY, value TEXT",
    "players": """id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, name TEXT,
        gcash TEXT, ref TEXT, qty INTEGER, status TEXT,
        method TEXT DEFAULT '', serials TEXT DEFAULT ''""",
    "cards": """id INTEGER PRIMARY KEY AUTOINCREMENT, player_id INTEGER,
        numbers TEXT, fingerprint TEXT UNIQUE""",
    "draws": """id INTEGER PRIMARY KEY AUTOINCREMENT, game INTEGER, number INTEGER,
        UNIQUE (game, number)""",
    "results": "game INTEGER PRIMARY KEY, winners TEXT, prize REAL, balls INTEGER",
    "photos": """id INTEGER PRIMARY KEY AUTOINCREMENT, player_id INTEGER, image TEXT,
        added TEXT""",
    "mycards": """id INTEGER PRIMARY KEY AUTOINCREMENT, player_id INTEGER,
        photo_id INTEGER, numbers TEXT, confirmed INTEGER DEFAULT 0""",
    "claims": """game INTEGER, player_id INTEGER, balls INTEGER,
        PRIMARY KEY (game, player_id)""",
}


def connect():
    return closing(sqlite3.connect(DB, timeout=20))


def run(sql, args=()):
    with connect() as con, con:
        return con.execute(sql, args).fetchall()


def setup():
    for table, columns in TABLES.items():
        run(f"CREATE TABLE IF NOT EXISTS {table} ({columns})")
    have = [c[1] for c in run("PRAGMA table_info(players)")]
    for column in ("method", "serials"):  # missing in the first version
        if column not in have:
            try:
                run(f"ALTER TABLE players ADD COLUMN {column} TEXT DEFAULT ''")
            except sqlite3.OperationalError as err:  # another visitor just did it
                if "duplicate column" not in str(err):
                    raise
    run("UPDATE settings SET value = ? WHERE key = 'title' AND value = ?",
        (TITLE, OLD_TITLE))


def get(key, default=""):
    row = run("SELECT value FROM settings WHERE key = ?", (key,))
    return row[0][0] if row else default


def put(key, value):
    run("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, str(value)))


def cash(prize):
    """Return the amount if a prize is only money, like ₱500 or 500 pesos."""
    match = re.fullmatch(r"(?:₱|php|p)?\s*(\d[\d,]*(?:\.\d{1,2})?)\s*(?:pesos?|php)?",
                         prize.strip(), re.I)
    return float(match[1].replace(",", "")) if match else 0


def read_prize(value):
    """Tidy a prize. Money becomes ₱1,500 and anything else stays as typed."""
    text = clean(str(value or ""))
    if re.fullmatch(r"[₱\s]*0+(\.0+)?", text):
        return ""
    return pesos(cash(text)) if cash(text) else text


def share_of(prize, winners):
    """Split cash equally, rounding down to the centavo. Items can't be split."""
    if cash(prize) and len(winners) > 1:
        return pesos(int(round(cash(prize) * 100)) // len(winners) / 100)
    return prize


def list_prizes(prizes):
    """Sum up prizes for a message: '₱2,000 cash, Electric fan'."""
    money = sum(cash(prize) for prize in prizes)
    items = list(dict.fromkeys(p for p in prizes if p and not cash(p)))
    return ", ".join(([f"{pesos(money)} cash"] if money else []) + items)


def plain(text):
    """Stop symbols in typed text from being read as formatting."""
    return re.sub(r"([\\`*_\[\]$~<>#:])", r"\\\1", text)


def is_digital():
    return get("mode", PRINTED) == DIGITAL


def pay_info(method):
    """Return (account details, QR picture) for one payment method."""
    details = get(f"info_{method}", get("pay_to") if method == "GCash" else "")
    picture = get(f"qr_{method}")
    return details, base64.b64decode(picture) if picture else None


def cards_sold():
    return run("SELECT COALESCE(SUM(qty), 0) FROM players WHERE status = 'paid'")[0][0]


def get_prizes():
    saved = json.loads(get("prizes", "[]"))
    if len(saved) != len(GAMES):
        return [""] * len(GAMES)
    return [read_prize(prize) for prize in saved]


def current_game():
    value = get("current")
    return int(value) if value else None


def get_draws(game):
    return [n for (n,) in run("SELECT number FROM draws WHERE game = ? ORDER BY id",
                              (game,))]


def get_results():
    return {game: {"winners": json.loads(winners), "prize": read_prize(prize), "balls": balls}
            for game, winners, prize, balls in run("SELECT * FROM results")}


def make_card():
    columns = [RANDOM.sample(range(c * 15 + 1, c * 15 + 16), 5) for c in range(5)]
    numbers = [columns[i % 5][i // 5] for i in range(25)]
    numbers[FREE] = 0
    return numbers


def add_cards(con, player_id, qty):
    """Give a player new cards. No two cards ever hold the same 24 numbers."""
    made = 0
    while made < qty:
        numbers = make_card()
        made += con.execute(
            "INSERT OR IGNORE INTO cards (player_id, numbers, fingerprint) "
            "VALUES (?, ?, ?)",
            (player_id, json.dumps(numbers), json.dumps(sorted(numbers)))).rowcount


def add_player(name, gcash, ref, qty, method, status="pending", serials=""):
    while True:  # six digits are easy to remember and to type on a phone
        code = str(RANDOM.randrange(100000, 1000000))
        if not run("SELECT 1 FROM players WHERE code = ?", (code,)):
            break
    digital = is_digital()
    with connect() as con, con:
        player_id = con.execute(
            "INSERT INTO players (code, name, gcash, ref, qty, status, method, "
            "serials) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (code, name, gcash, ref, qty, status, method, serials)).lastrowid
        if status == "paid" and digital:
            add_cards(con, player_id, qty)
    return code


def confirm_player(player_id, serials=""):
    digital = is_digital()
    with connect() as con, con:
        # The status check means a double tap can't hand out cards twice.
        if con.execute("UPDATE players SET status = 'paid', serials = ? "
                       "WHERE id = ? AND status = 'pending'",
                       (serials, player_id)).rowcount and digital:
            qty = con.execute("SELECT qty FROM players WHERE id = ?",
                              (player_id,)).fetchone()[0]
            add_cards(con, player_id, qty)


def set_mode(mode):
    """Change card type. Digital mode makes cards for players who lack them."""
    put("mode", mode)
    if mode == DIGITAL:
        with connect() as con, con:
            for player_id, qty in con.execute(
                    "SELECT id, qty FROM players WHERE status = 'paid' AND id NOT IN "
                    "(SELECT player_id FROM cards)").fetchall():
                add_cards(con, player_id, qty)


def remove_player(player_id):
    with connect() as con, con:
        for table in ("cards", "photos", "claims", "mycards"):
            con.execute(f"DELETE FROM {table} WHERE player_id = ?", (player_id,))
        con.execute("UPDATE players SET status = 'removed' WHERE id = ?", (player_id,))


def open_picture(upload, size):
    """Return an uploaded picture, turned upright and shrunk, or None if unreadable."""
    try:
        image = ImageOps.exif_transpose(Image.open(upload)).convert("RGB")
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    image.thumbnail((size, size))
    return image


def get_items(player_id):
    """A player's printed cards: photos, typed cards, or photos with their numbers."""
    rows = run("SELECT photos.id, image, added, mycards.id, numbers, confirmed FROM photos "
               "LEFT JOIN mycards ON photo_id = photos.id WHERE photos.player_id = ? "
               "ORDER BY photos.id", (player_id,))
    rows += run("SELECT NULL, NULL, '', id, numbers, confirmed FROM mycards "
                "WHERE player_id = ? AND photo_id IS NULL ORDER BY id", (player_id,))
    return [{"photo": photo, "image": base64.b64decode(image) if image else None,
             "added": added, "card": card, "ok": bool(ok),
             "numbers": json.loads(numbers) if numbers else None}
            for photo, image, added, card, numbers, ok in rows]


def count_items(player_id):
    """Return (cards added, cards whose numbers are checked)."""
    photos = run("SELECT COUNT(*) FROM photos WHERE player_id = ?", (player_id,))[0][0]
    typed, ok = run("SELECT COALESCE(SUM(photo_id IS NULL), 0), "
                    "COALESCE(SUM(confirmed), 0) FROM mycards WHERE player_id = ?",
                    (player_id,))[0]
    return photos + typed, ok


def read_photo(photo_id):
    """Read the numbers in a saved photo. Unsure squares stay empty."""
    row = run("SELECT player_id, image FROM photos WHERE id = ?", (photo_id,))
    if not row or run("SELECT 1 FROM mycards WHERE photo_id = ?", (photo_id,)):
        return
    try:
        import card_reader
        numbers = card_reader.read_card(Image.open(io.BytesIO(base64.b64decode(row[0][1]))))
    except Exception as err:  # never block a player: they can type the numbers
        print("Card reading failed:", repr(err))
        numbers = EMPTY_CARD
    run("INSERT INTO mycards (player_id, photo_id, numbers) SELECT ?, ?, ? WHERE NOT "
        "EXISTS (SELECT 1 FROM mycards WHERE photo_id = ?)",
        (row[0][0], photo_id, json.dumps(numbers), photo_id))


def add_photos(player_id, uploads):
    """Save card photos and read them. Return an error message, or an empty string."""
    if not uploads:
        return t("Choose a photo first.")
    if current_game() is not None:
        return t("Card photos are locked while a game is being played.")
    qty = run("SELECT qty FROM players WHERE id = ?", (player_id,))[0][0]
    have = count_items(player_id)[0]
    if have + len(uploads) > qty:
        return t("One photo per card. Cards: {qty}, photos already here: {have}.",
                 qty=qty, have=have)
    pictures = [open_picture(upload, 1100) for upload in uploads]
    if None in pictures:
        return t("One of the photos couldn't be opened. Try a screenshot of it.")
    now = datetime.now(timezone(timedelta(hours=8))).strftime("%b %d, %I:%M %p")
    for picture in pictures:
        out = io.BytesIO()
        picture.save(out, "JPEG", quality=80)
        with connect() as con, con:
            photo_id = con.execute(
                "INSERT INTO photos (player_id, image, added) VALUES (?, ?, ?)",
                (player_id, base64.b64encode(out.getvalue()).decode(), now)).lastrowid
        read_photo(photo_id)
    return ""


def check_numbers(card_id, numbers):
    """Return a message about the first problem on a card, or an empty string."""
    if None in numbers:
        return t("Fill in all the empty squares.")
    for i, number in enumerate(numbers):
        low = i % 5 * 15 + 1
        if i != FREE and not low <= number <= low + 14:
            return t("Check the number {number}. Column {letter} only has {low} to {high}.",
                     number=number, letter="BINGO"[i % 5], low=low, high=low + 14)
    twice = [n for n in numbers if numbers.count(n) > 1]
    if twice:
        return t("The number {number} is on the card twice.", number=twice[0])
    for (other,) in run("SELECT numbers FROM mycards WHERE confirmed AND id != ?",
                        (card_id,)):
        if json.loads(other) == numbers:
            return t("Another card already has these same numbers. Please ask the host.")
    return ""


@st.cache_data(max_entries=300, show_spinner=False)
def progress(game, drawn, cards):
    """Return (bingos, {numbers still needed: how many cards}).

    Each bingo is (how many balls it took, card id), earliest first.
    """
    bingos, needed = [], {}
    for card_id, numbers in cards:
        numbers = json.loads(numbers)
        missing = card_status(numbers, game, set(drawn))[0]
        needed[missing] = needed.get(missing, 0) + 1
        if missing == 0:
            balls = next(k for k in range(len(drawn) + 1)
                         if card_status(numbers, game, set(drawn[:k]))[0] == 0)
            bingos.append((balls, card_id))
    return sorted(bingos), needed


def printed_progress(game, drawn):
    return progress(game, tuple(drawn), tuple(run(
        "SELECT id, numbers FROM mycards WHERE confirmed ORDER BY id")))


def card_label(card_id):
    """'Ana', or 'Ana, card 2' when the player has more than one card."""
    player_id, name, qty = run(
        "SELECT players.id, name, qty FROM mycards JOIN players "
        "ON players.id = player_id WHERE mycards.id = ?", (card_id,))[0]
    order = [item["card"] for item in get_items(player_id)]
    return f"{name}, card {order.index(card_id) + 1}" if qty > 1 else name


def get_claims(game):
    return run("SELECT player_id, name, balls FROM claims JOIN players "
               "ON players.id = player_id WHERE game = ? ORDER BY balls, claims.rowid",
               (game,))


def cards_version():
    return run("SELECT COUNT(*), COALESCE(MAX(id), 0) FROM cards")[0]


@st.cache_data(max_entries=200, show_spinner=False)
def standings(db, version, game, drawn):
    """Return (winners, {numbers still needed: how many cards})."""
    winners, needed = [], {}
    for card_id, numbers, name in run(
            "SELECT cards.id, numbers, name FROM cards "
            "JOIN players ON players.id = player_id ORDER BY cards.id"):
        missing, _ = card_status(json.loads(numbers), game, set(drawn))
        needed[missing] = needed.get(missing, 0) + 1
        if missing == 0:
            winners.append([card_id, name])
    return winners, needed


def get_standings(game, drawn):
    if not is_digital():  # the host confirms winners on printed cards
        return [], printed_progress(game, drawn)[1]
    return standings(DB, cards_version(), game, tuple(drawn))


# -------------------------------------------------------------- helpers

def clean(text):
    return " ".join(text.split())


def to_gcash(text):
    match = re.fullmatch(r"(?:0|63)?(9[0-9]{9})", re.sub(r"[\s()+.-]", "", text))
    return "0" + match[1] if match else None


def show_gcash(number):
    return f"{number[:4]} {number[4:7]} {number[7:]}" if number else "none"


def pesos(amount):
    return f"₱{amount:,.2f}".removesuffix(".00")


def prize_html(prize):
    return t("Prize: {prize}", prize=escape(prize) or t("to be announced"))


def html(code):
    st.markdown(code, unsafe_allow_html=True)


# ------------------------------------------------------------- pictures

def shape_picture(game):
    shapes = GAMES[game][2]
    squares = shapes[0] if shapes else [0, 3, 6, 9, 15, 18, 21, 24]
    cells = "".join(f'<i class="{"on" if i in squares else ""}"></i>' for i in range(25))
    return f'<div class="mini">{cells}</div>'


def card_picture(numbers, drawn, target):
    cells = "".join(f"<b>{x}</b>" for x in "BINGO")
    for i, number in enumerate(numbers):
        classes = ("hit " if i == FREE or number in drawn else "") + (
            "want" if i in target else "")
        cells += f'<span class="{classes}">{"★" if i == FREE else number}</span>'
    html(f'<div class="card">{cells}</div>')


def balls_html(drawn):
    if not drawn:
        return ""
    last = drawn[-1]
    before = "".join(f"<i>{letter(n)}{n}</i>" for n in drawn[-2:-6:-1])
    return (f'<div class="balls"><div class="ball"><small>{letter(last)}</small>{last}'
            f'</div><div class="before">{before}</div></div>')


def board_html(drawn):
    cells = ""
    for row in range(5):
        cells += f"<b>{'BINGO'[row]}</b>"
        for n in range(row * 15 + 1, row * 15 + 16):
            cells += f'<span class="{"hit" if n in drawn else ""}">{n}</span>'
    return f'<div class="board">{cells}</div>'


def game_html(game):
    name, how, _ = GAMES[game]
    return (f'<div class="now">{shape_picture(game)}<div><h2>{name}</h2><p>{t(how)}</p>'
            f"<p><strong>{prize_html(get_prizes()[game])}</strong></p></div></div>")


def winner_ticket(game, winners, prize, key):
    with st.container(key=key):
        st.subheader("🏆 BINGO!", anchor=False)
        for card_id, name in winners:
            st.text(f"{name}, card {card_id}" if card_id else name)
        if prize:
            tie = "" if len(winners) == 1 else (
                ", " + t("{amount} per winner", amount=share_of(prize, winners)) if cash(prize) else
                "\n" + t("It's a tie! The host will decide how to share this prize."))
            st.text(f"{GAMES[game][0]}: {prize}{tie}")


# ---------------------------------------------------------- shared views

def show_sponsors():
    if get("sponsors"):
        st.text("💚 " + t("Thank you to our sponsors: {names}", names=get("sponsors")))


@st.fragment(run_every=10)
def event_info():
    """Date, live video and host message, shown above every player page."""
    if get("when"):
        st.text(f"📅 {get('when')}")
    if get("video"):
        st.link_button(t("Watch the live video"), get("video"))
    if get("message"):
        st.info("📢 " + t("Message from the host"))
        st.text(get("message"))
    show_sponsors()


def live_view(key, big=False):
    """Show the game being played, or the last one that finished."""
    game = current_game()
    results = get_results()
    if game is None:
        if results:
            last = get("last_game")
            if last and int(last) in results:
                done = results[int(last)]
                st.subheader(t("Last game"), anchor=False)
                winner_ticket(int(last), done["winners"], done["prize"], f"winner_{key}")
        st.info(t("The draw hasn't started yet. This page updates by itself.")
                if not results else t("All games are finished. Thank you for playing!")
                if len(results) == len(GAMES) else
                t("Waiting for the next game. This page updates by itself."))
        return None, []

    drawn = get_draws(game)
    if big:
        html(f'<div class="screen"><div>{game_html(game)}{balls_html(drawn)}</div>'
             f"{board_html(drawn)}</div>")
    else:
        html(game_html(game))
    winners, needed = get_standings(game, drawn)
    if winners:
        winner_ticket(game, winners, get_prizes()[game], f"winner_{key}")
    if not is_digital():
        for balls, card_id in printed_progress(game, drawn)[0]:
            st.warning("🔔 " + t("BINGO! The host is checking this card."))
            st.text(t("{name} completed it on ball {n}", name=card_label(card_id), n=balls))
    for _, caller, balls in get_claims(game):
        st.warning("🔔 " + t("Someone called BINGO! The host is checking."))
        st.text(t("{name} called after {n} numbers", name=caller, n=balls))
    if not big:
        html(balls_html(drawn) + board_html(drawn))
    st.caption(t("Numbers drawn: {n}", n=len(drawn)))
    if not winners and drawn and needed:
        closest = min(needed, default=0)
        if closest and closest <= 3:
            st.text("🔥 " + t("Cards needing only {n} more: {cards}", n=closest,
                             cards=needed[closest]))
    return game, drawn


@st.fragment(run_every=REFRESH)
def screen_page():
    if get("message"):
        st.text(f"📢 {get('message')}")
    live_view("screen", big=True)
    show_sponsors()


def games_view():
    results, prizes, now = get_results(), get_prizes(), current_game()
    for title, numbers in ((t("Blackout games"), [i for i, g in enumerate(GAMES)
                                               if g[0].startswith("Blackout")]),
                           (t("Consolation games"), [i for i, g in enumerate(GAMES)
                                                  if not g[0].startswith("Blackout")])):
        st.header(f"{title} ({len(numbers)})", anchor=False)
        for i in numbers:
            name, how, _ = GAMES[i]
            tag = (" · " + t("Playing now") if i == now else
                   " · " + t("Finished") if i in results else "")
            html(f'<div class="game">{shape_picture(i)}<div><strong>{name}{tag}</strong>'
                 f"<p>{t(how)}</p><p>{prize_html(prizes[i])}</p></div></div>")
            if i in results:
                st.text("🏆 " + ", ".join(f"{n} (card {c})" if c else n
                                          for c, n in results[i]["winners"]))


# --------------------------------------------------------------- players

def join_view():
    st.caption(t("Already registered? Open the {tab} tab and type your player code.",
                 tab=t("My cards")))
    if get("open") != "yes":
        st.info(t("Registration is closed right now."))
        return
    qty = int(st.number_input(t("How many cards?"), 1, MAX_CARDS, 1))
    html(f'<div class="pay"><span>{t("Total to pay")}</span><b>{pesos(qty * PRICE)}</b>'
         f'<span>{t("{amount} per card", amount=pesos(PRICE))}</span></div>')
    methods = [m for m in QR_METHODS if any(pay_info(m))] + [CASH]
    method = st.radio(t("How will you pay?"), methods, horizontal=True)
    total = pesos(qty * PRICE)
    if method == CASH:
        st.text(t("1. Register below, then give {total} in cash to the host.",
                  total=total))
    else:
        details, picture = pay_info(method)
        if details:
            st.text(t("1. Send {total} by {method} to:", total=total, method=method)
                    + f"\n{details}")
        else:
            st.text(t("1. Send {total} by {method}.", total=total, method=method))
        if picture:
            st.image(picture, width=300)
            st.caption(t("On the same phone? Take a screenshot, then upload it in your "
                         "bank or GCash app's QR scanner. Check the name before you "
                         "send."))
        st.text(t("2. Fill this in after you pay:"))
    with st.form("join"):
        name = clean(st.text_input(t("Your name"), max_chars=40))
        mobile = st.text_input(t("Your mobile number"), max_chars=20,
                               placeholder="09XX XXX XXXX")
        ref = "" if method == CASH else re.sub(r"[\s-]", "", st.text_input(
            t("{method} reference number", method=method), max_chars=40)).upper()
        st.caption(t("Only the host sees your mobile number and payment details."))
        sent = st.form_submit_button(t("Register my cards"), type="primary")
    if not sent:
        return
    if not name:
        st.error(t("Please enter your name."))
    elif to_gcash(mobile) is None:
        st.error(t("Check your mobile number. It should look like 0917 123 4567."))
    elif method != CASH and not re.fullmatch(r"[A-Z0-9]{4,30}", ref):
        st.error(t("Check the reference number. It's on your payment receipt."))
    elif get("open") != "yes":
        st.error(t("Sorry, registration has just closed."))
    else:
        st.query_params["code"] = add_player(name, to_gcash(mobile), ref, qty, method)
        st.session_state.go_to_top = True
        st.rerun()


@st.fragment(run_every=REFRESH)
def live_public():
    live_view("public")


def player_link(code, lang):
    return f"{app_link()}/?code={code}" + ("" if lang == "tl" else f"&lang={lang}")


def registered_guide(code, qty, status, method, added, checked):
    """The big 'you are registered' message, the code, and what to do next."""
    paid, printed = status == "paid", not is_digital()
    ready = paid and (checked >= qty or not printed)
    if ready:
        title = t("You're all set!")
        note = t("Your bingo card is ready. Come back here when the game starts.")
    else:
        title, note = t("You are registered!"), t("Wait for your bingo card.")
        if printed and added > checked:
            note = t("Almost done! Check the numbers on your card below.")
    html(f'<div class="yes"><b>✓</b><strong>{title}</strong><span>{note}</span></div>')
    html(f'<div class="code"><span>{t("REMEMBER YOUR PLAYER CODE")}</span>'
         f'<b>{escape(code)}</b><em>'
         f'{t("Take a screenshot now! You need this code to open your page again.")}'
         "</em></div>")
    if not app_link().startswith("["):
        st.caption(t("Or copy your own link and send it to yourself:"))
        st.code(player_link(code, st.session_state.lang), language=None, wrap_lines=True)

    amount = pesos(qty * PRICE)
    steps = [(True, t("Register")),
             (paid, t("Payment confirmed") if paid else
              t("Give {amount} in cash to the host", amount=amount) if method == CASH
              else t("Host checks your payment of {amount}", amount=amount))]
    if printed:
        steps += [(added > 0, t("Wait for your bingo card from the host")),
                  (added >= qty, t("Upload a photo of your card, or let the host do it")),
                  (checked >= qty, t("Check that the numbers match your card"))]
    steps.append((False, t("Come back to this page when the game starts")
                  + (f" ({escape(get('when'))})" if get("when") else "")))
    now = next(i for i, (done, _) in enumerate(steps) if not done)
    rows = "".join(
        f'<li class="{"done" if done else "now" if i == now else ""}">'
        f'<b>{"✓" if done else i + 1}</b><span>{text}'
        + (f' <i>{t("Now")}</i>' if i == now < len(steps) - 1 else "")
        + "</span></li>"
        for i, (done, text) in enumerate(steps))
    st.header(t("What to do next"), anchor=False)
    html(f'<ol class="steps">{rows}</ol>')


@st.fragment(run_every=REFRESH)
def live_player(code):
    row = run("SELECT id, name, qty, status, method, serials FROM players "
              "WHERE code = ?", (code,))
    if not row:
        st.error(t("That player code wasn't found. Check it and try again."))
        return
    player_id, name, qty, status, method, serials = row[0]
    if status == "removed":
        st.error(t("This registration was not accepted. Please message the host."))
        return

    # The upload box sits outside this live part, so refresh the whole page when
    # something changes that should show or hide it.
    playing = current_game() is not None
    added, checked = count_items(player_id)
    state, before = (status, playing, added, checked), st.session_state.get(f"state{code}")
    st.session_state[f"state{code}"] = state
    if before not in (None, state):
        st.rerun()

    if status == "pending" or not playing:
        registered_guide(code, qty, status, method, added, checked)
    st.text(t("Player: {name}", name=name) + "\n" + t("Player code: {code}", code=code))
    if status == "pending":
        return

    if not is_digital():
        st.text(t("Cards paid: {n}", n=qty) + (
            "\n" + t("Card numbers: {numbers}", numbers=serials) if serials else ""))
        if not playing and not get_results():
            return
        game, drawn = live_view("player")
        if game is not None and drawn:
            if player_id in [c[0] for c in get_claims(game)]:
                st.text(t("You called BINGO. Please wait for the host."))
            else:
                st.caption(t("Tap this only when your card has: {game}.",
                             game=GAMES[game][0]))
                if st.button(t("Call BINGO!"), type="primary"):
                    run("INSERT OR IGNORE INTO claims VALUES (?, ?, ?)",
                        (game, player_id, len(get_draws(game))))
                    st.rerun()
        if game is not None:
            marked_cards(player_id, game, drawn)
        return

    game, drawn = live_view("player")
    cards = [(card_id, json.loads(numbers)) for card_id, numbers in
             run("SELECT id, numbers FROM cards WHERE player_id = ? ORDER BY id",
                 (player_id,))]
    st.header(f"{t('My cards')} ({len(cards)})", anchor=False)
    if game is None:
        for card_id, numbers in cards:
            st.text(f"Card {card_id}")
            card_picture(numbers, [], [])
        return
    st.caption(t("Numbers are marked for you. Outlined squares are what you need."))
    checked = [(*card_status(numbers, game, set(drawn)), card_id, numbers)
               for card_id, numbers in cards]
    for missing, target, card_id, numbers in sorted(checked, key=lambda c: (c[0], c[2])):
        st.text(f"Card {card_id}: " + (t("needs {n} more", n=missing) if missing
                                        else "BINGO! 🎉"))
        card_picture(numbers, drawn, target)


def marked_cards(player_id, game, drawn):
    """During a game: the player's cards, marked for them, closest to bingo first."""
    items = list(enumerate(get_items(player_id), 1))
    ready = [(*card_status(item["numbers"], game, set(drawn)), i, item)
             for i, item in items if item["ok"]]
    if ready:
        st.header(t("My cards"), anchor=False)
        st.caption(t("Numbers are marked for you. Outlined squares are what you need."))
    for missing, target, i, item in sorted(ready, key=lambda row: (row[0], row[2])):
        st.text(f"Card {i}: " + (t("needs {n} more", n=missing) if missing
                                 else "BINGO! 🎉"))
        card_picture(item["numbers"], drawn, target)
    for i, item in items:
        if not item["ok"]:
            st.warning(t("Card {n} isn't marked for you because its numbers weren't "
                         "checked. Please mark your printed card.", n=i))
            if item["image"]:
                st.image(item["image"])


def card_editor(item, number):
    """Photo beside a 5 by 5 grid, so a person can compare and fix the numbers."""
    filled = sum(1 for n in item["numbers"] if n)
    st.subheader(t("Check card {n}", n=number), anchor=False)
    if item["image"]:
        st.image(item["image"])
    st.text(t("We read {n} of 24 numbers. Compare each one with the card. Fix any "
              "mistakes and fill in the red squares.", n=filled) if filled else
            t("Type the 24 numbers exactly as they are on the card."))
    with st.form(f"form{item['card']}"):
        with st.container(key=f"grid{item['card']}"):
            for column, name in zip(st.columns(5), "BINGO"):
                column.markdown(f'<div class="head">{name}</div>', unsafe_allow_html=True)
            typed = []
            for row in range(5):
                for i, column in enumerate(st.columns(5), row * 5):
                    if i == FREE:
                        column.markdown('<div class="head star">★</div>',
                                        unsafe_allow_html=True)
                        typed.append(0)
                        continue
                    typed.append(column.number_input(
                        f"{'BINGO'[i % 5]}{row + 1}", value=item["numbers"][i], step=1,
                        format="%d", placeholder="?", label_visibility="collapsed",
                        key=f"n{item['card']}_{i}"))
        if st.form_submit_button(t("The numbers are correct"), type="primary"):
            problem = (t("Card photos are locked while a game is being played.")
                       if current_game() is not None
                       else check_numbers(item["card"], typed))
            if problem:
                st.error(problem)
            else:
                run("UPDATE mycards SET numbers = ?, confirmed = 1 WHERE id = ?",
                    (json.dumps(typed), item["card"]))
                st.rerun()


def remove_button(item):
    key = f"rm{item['photo']}_{item['card']}"
    if st.button(t("Remove this card"), key=key) and current_game() is None:
        run("DELETE FROM mycards WHERE id = ?", (item["card"],))
        run("DELETE FROM photos WHERE id = ?", (item["photo"],))
        st.rerun()


def edit_cards(player_id, qty):
    """Add cards and check their numbers. Used by players and by the host.

    Kept outside the live part of the page so updates can't interrupt typing.
    """
    items = list(enumerate(get_items(player_id), 1))
    for number, item in items:
        if item["ok"]:
            continue
        if item["numbers"] is None:
            st.subheader(t("Check card {n}", n=number), anchor=False)
            st.image(item["image"])
            if st.button(t("Read the numbers in this photo"), type="primary",
                         key=f"read{item['photo']}"):
                with st.spinner(t("Reading the numbers. This can take a minute.")):
                    read_photo(item["photo"])
                st.rerun()
        else:
            card_editor(item, number)
        remove_button(item)

    if len(items) < qty:
        with st.form(f"photos{player_id}", clear_on_submit=True):
            st.subheader("📷 " + t("Got your bingo card? Upload its photo here"),
                         anchor=False)
            st.caption(t("The app reads the numbers and marks them for you during the "
                         "game. Show the whole card, close up and without glare."))
            uploads = st.file_uploader(t("Photo of your card"), accept_multiple_files=True,
                                       type=["jpg", "jpeg", "png", "webp"])
            if st.form_submit_button(t("Save my card photo")):
                with st.spinner(t("Reading the numbers. This can take a minute.")):
                    problem = add_photos(player_id, uploads)
                if problem:
                    st.error(problem)
                else:
                    st.rerun()
        if st.button(t("No photo? Type the numbers"), key=f"type{player_id}"):
            if count_items(player_id)[0] < qty and current_game() is None:
                run("INSERT INTO mycards (player_id, numbers) VALUES (?, ?)",
                    (player_id, json.dumps(EMPTY_CARD)))
            st.rerun()

    for number, item in items:
        if item["ok"]:
            st.text(f"✅ Card {number}")
            card_picture(item["numbers"], [], [])
            if st.button(t("Change the numbers"), key=f"change{item['card']}"):
                if current_game() is None:
                    run("UPDATE mycards SET confirmed = 0 WHERE id = ?", (item["card"],))
                st.rerun()
            remove_button(item)


def my_cards_section(code):
    row = run("SELECT id, qty FROM players WHERE code = ? AND status = 'paid'", (code,))
    if row and not is_digital() and current_game() is None:
        edit_cards(*row[0])
        st.caption(t("Can't upload it? Send the photo to the host, who can add it for "
                     "you."))


def scroll_to_top():
    """Bring the big 'you are registered' message into view after the form is sent."""
    script = """<script>
        const page = window.parent.document.querySelector('[data-testid="stMain"]');
        const go = () => page && page.scrollTo(0, 0);
        go(); setTimeout(go, 300); setTimeout(go, 900);
    </script>"""
    if hasattr(st, "iframe"):
        st.iframe(script, height=1)
    else:  # older Streamlit
        from streamlit.components.v1 import html as old_iframe
        old_iframe(script, height=0)


def player_page():
    read_language()
    st.title(get("title", TITLE), anchor=False)
    language_picker()
    event_info()
    code = st.query_params.get("code", "").strip().upper()
    if code:
        if st.session_state.pop("go_to_top", False):
            scroll_to_top()
        live_player(code)
        my_cards_section(code)
        if st.button(t("Back to the main page")):
            del st.query_params["code"]
            st.rerun()
        return
    join, live, games, mine = st.tabs([t("Join"), t("Live draw"), t("Games"),
                                        t("My cards")])
    with join:
        join_view()
    with live:
        live_public()
    with games:
        games_view()
    with mine:
        with st.form("find"):
            entered = re.sub(r"\s", "", st.text_input(t("Your player code"),
                                                      max_chars=12)).upper()
            st.caption(t("Forgot your code? Ask the host."))
            if st.form_submit_button(t("Show my cards")) and entered:
                st.query_params["code"] = entered
                st.rerun()


# ------------------------------------------------------------------ host

def draw_tab():
    game = current_game()
    if game is None:
        results = get_results()
        left = [i for i in range(len(GAMES)) if i not in results]
        cards = cards_version()[0] if is_digital() else cards_sold()
        waiting = run("SELECT COUNT(*) FROM players WHERE status = 'pending'")[0][0]
        if not left:
            st.success("All games are finished.")
        else:
            if waiting:
                st.warning(f"Payments still to check: {waiting}. Those players "
                           "aren't in the game yet.")
            with st.form("start"):
                choice = st.selectbox("Next game", left,
                                      format_func=lambda i: GAMES[i][0])
                if not is_digital():
                    ready = run("SELECT COUNT(*) FROM mycards WHERE confirmed")[0][0]
                    if ready < cards:
                        st.caption(f"Automatic marking is ready for {ready} of {cards} "
                                   "cards. The others need to be marked by hand.")
                st.caption(f"Cards in play: {cards}. Starting a game closes "
                           "registration and begins a fresh draw.")
                if st.form_submit_button("Start this game", type="primary"):
                    if not cards:
                        st.error("Confirm at least one player first.")
                    else:
                        run("DELETE FROM draws WHERE game = ?", (choice,))
                        run("DELETE FROM claims WHERE game = ?", (choice,))
                        put("open", "no")
                        put("current", choice)
                        st.rerun()
        last = get("last_game")
        if last and int(last) in results and st.button(
                f"Reopen {GAMES[int(last)][0]} to fix the winner"):
            run("DELETE FROM results WHERE game = ?", (int(last),))
            put("paid_out", json.dumps([k for k in json.loads(get("paid_out", "[]"))
                                        if not k.startswith(f"{last}:")]))
            put("current", last)
            st.rerun()
        live_view("host")
        return

    if not is_digital():
        host_claims(game)
    drawn = get_draws(game)
    winners, _ = get_standings(game, drawn)
    if winners:
        if st.button("Save winner and finish game", type="primary"):
            finish_game(game, winners, drawn)
    else:
        with st.form("ball", clear_on_submit=True):
            text = st.text_input("Number drawn", placeholder="B7 or 7")
            if st.form_submit_button("Add number", type="primary"):
                number = read_ball(text)
                if number is None:
                    st.error("Enter a number from 1 to 75. If you add a letter, it "
                             "has to match, like B7 or O70.")
                elif number in drawn:
                    st.error(f"{letter(number)}{number} was already drawn.")
                else:
                    add_ball(game, number)
        if len(drawn) < 75 and st.button("Or let the app draw one"):
            add_ball(game, RANDOM.choice([n for n in range(1, 76) if n not in drawn]))
    if drawn and st.button(f"Undo last number ({letter(drawn[-1])}{drawn[-1]})"):
        run("DELETE FROM draws WHERE game = ? AND number = ?", (game, drawn[-1]))
        st.rerun()
    if drawn and not is_digital():
        printed_winner(game, drawn)
    live_view("host")
    with st.form("cancel"):
        sure = st.checkbox("Yes, cancel this game and erase its numbers")
        if st.form_submit_button("Cancel game") and sure:
            run("DELETE FROM draws WHERE game = ?", (game,))
            run("DELETE FROM claims WHERE game = ?", (game,))
            put("current", "")
            st.rerun()


@st.fragment(run_every=REFRESH)
def host_claims(game):
    """Alert the host to every bingo: found by the app, or called from a phone."""
    drawn = get_draws(game)
    for balls, card_id in printed_progress(game, drawn)[0]:
        with st.container(border=True):
            st.warning("🔔 BINGO found! Check it before you save the winner.")
            st.text(f"{card_label(card_id)} completed it on ball {balls}")
            player_id, photo_id, numbers = run(
                "SELECT player_id, photo_id, numbers FROM mycards WHERE id = ?",
                (card_id,))[0]
            numbers = json.loads(numbers)
            card_picture(numbers, drawn, card_status(numbers, game, set(drawn))[1])
            photo = run("SELECT image FROM photos WHERE id = ?", (photo_id,))
            if photo:
                st.caption("Make sure these numbers match the photo:")
                st.image(base64.b64decode(photo[0][0]))
            else:
                st.caption("Typed without a photo. Ask to see the printed card.")
            if st.button("Not a bingo, the numbers are wrong", key=f"bad{card_id}"):
                run("UPDATE mycards SET confirmed = 0 WHERE id = ?", (card_id,))
                st.rerun()
    for player_id, name, balls in get_claims(game):
        with st.container(border=True):
            st.warning("🔔 BINGO called from a phone!")
            st.text(f"{name} called after {balls} numbers")
            items = get_items(player_id)
            if not any(item["image"] for item in items):
                st.text("No card photo was uploaded.")
            for item in items:
                if item["image"]:
                    st.image(item["image"])
                    st.caption(f"Added {item['added']}")
            if st.button("Not a bingo, clear this call", key=f"clear{player_id}"):
                run("DELETE FROM claims WHERE game = ? AND player_id = ?",
                    (game, player_id))
                st.rerun()


def finish_game(game, winners, drawn):
    run("INSERT OR REPLACE INTO results VALUES (?, ?, ?, ?)",
        (game, json.dumps(winners), get_prizes()[game], len(drawn)))
    run("DELETE FROM claims WHERE game = ?", (game,))
    put("last_game", game)
    put("current", "")
    st.rerun()


def printed_winner(game, drawn):
    with st.form("check"):
        st.subheader("Someone called bingo?", anchor=False)
        text = st.text_input("Numbers on their winning squares",
                             placeholder="5 22 38 59 63")
        if st.form_submit_button("Check these numbers"):
            balls = [read_ball(x) for x in re.split(r"[\s,]+", text.strip()) if x]
            missing = [f"{letter(n)}{n}" for n in balls if n and n not in drawn]
            if not balls or None in balls:
                st.error("Enter numbers from 1 to 75 with spaces between them.")
            elif missing:
                st.error(f"Not a bingo yet. Not drawn: {', '.join(missing)}")
            else:
                st.success(f"All {len(set(balls))} numbers were drawn. Now check that "
                           f"they make this shape: {GAMES[game][0]}.")
    with st.form("winner"):
        bingos = printed_progress(game, drawn)[0]
        first = "\n".join(card_label(c) for balls, c in bingos if balls == bingos[0][0])
        names = st.text_area("Winner's name and card number", first,
                             key=f"winner{game}{first}",
                             placeholder="Ana, card 12", height=100)
        st.caption("If there's a tie, put each winner on a new line. Cash is "
                   "split equally.")
        if st.form_submit_button("Save winner and finish game", type="primary"):
            winners = [["", clean(line)[:80]] for line in names.splitlines()
                       if clean(line)]
            if winners:
                finish_game(game, winners, drawn)
            st.error("Enter the winner's name first.")


def add_ball(game, number):
    run("INSERT OR IGNORE INTO draws (game, number) VALUES (?, ?)", (game, number))
    st.rerun()


def players_tab():
    game = current_game()
    drawing = game is not None and bool(get_draws(game))
    if st.button("Refresh"):
        st.rerun()
    players = run("SELECT id, code, name, gcash, ref, qty, status, method, serials "
                  "FROM players ORDER BY id")
    printed = not is_digital()
    refs = [p[4] for p in players if p[4] and p[6] != "removed"]
    pending = [p for p in players if p[6] == "pending"]
    st.header(f"Payments to check ({len(pending)})", anchor=False)
    if drawing and pending:
        st.warning("Finish the game being drawn before you confirm more players.")
    for player_id, _, name, mobile, ref, qty, _, method, _ in pending:
        with st.container(border=True):
            st.text(f"{name}\nCards: {qty}, pays {pesos(qty * PRICE)}\n"
                    f"Pays by: {method or 'GCash'}\nMobile: {show_gcash(mobile)}"
                    + (f"\nReference: {ref}" if ref else ""))
            if ref and refs.count(ref) > 1:
                st.warning("Another registration used this same reference number.")
            serials = clean(st.text_input(
                "Printed card numbers (optional)", key=f"serials{player_id}",
                max_chars=200)) if printed else ""
            if st.button("Payment received", key=f"yes{player_id}", type="primary",
                         disabled=drawing):
                confirm_player(player_id, serials)
                st.rerun()
            if st.button("Not accepted", key=f"no{player_id}"):
                remove_player(player_id)
                st.rerun()

    paid = [p for p in players if p[6] == "paid"]
    st.header(f"Confirmed players ({len(paid)})", anchor=False)
    if paid:
        totals = {}
        for p in paid:
            method = p[7] or "GCash"
            totals[method] = totals.get(method, 0) + p[5] * PRICE
        st.text("\n".join(f"{m}: {pesos(t)}" for m, t in totals.items())
                + f"\nTotal: {pesos(sum(totals.values()))}")
        st.dataframe([{"Name": p[2], "Cards": p[5], "Paid by": p[7] or "GCash",
                       "Card numbers": p[8], "Mobile": show_gcash(p[3]),
                       "Reference": p[4], "Player code": p[1]} for p in paid],
                     hide_index=True)
    if paid or pending:
        player_message(pending + paid)
    if paid and printed:
        card_photos(paid)
    if drawing:
        return
    with st.form("cash", clear_on_submit=True):
        st.subheader("Add a player yourself", anchor=False)
        name = clean(st.text_input("Name", max_chars=40))
        qty = int(st.number_input("Cards", 1, MAX_CARDS, 1))
        method = st.selectbox("Paid by", [CASH] + QR_METHODS)
        serials = clean(st.text_input("Card numbers (optional)", max_chars=200)
                        ) if printed else ""
        if st.form_submit_button("Add player"):
            if name:
                add_player(name, "", "", qty, method, "paid", serials)
                st.rerun()
            st.error("Enter a name first.")
    if paid:
        with st.form("remove"):
            st.subheader("Remove a player", anchor=False)
            names = {p[0]: f"{p[2]} ({p[1]})" for p in paid}
            chosen = st.selectbox("Player", list(names),
                                  format_func=lambda i: names.get(i, "Removed"))
            sure = st.checkbox("Yes, remove this player and their cards")
            if st.form_submit_button("Remove player") and sure:
                remove_player(chosen)
                st.rerun()


def player_message(people):
    st.header("Send a player their code", anchor=False)
    names = {p[0]: f"{p[2]} ({p[1]})" for p in people}
    chosen = st.selectbox("Player to message", list(names),
                          format_func=lambda i: names.get(i, "Removed"))
    lang = st.selectbox("Language for this player", list(LANGUAGES),
                        format_func=LANGUAGES.get)
    person = next((p for p in people if p[0] == chosen), None)
    if person:
        lines = [t("Hi {name}! You are registered for {title}.", lang, name=person[2],
                   title=get("title", TITLE)),
                 "🔑 " + t("Player code: {code}", lang, code=person[1]),
                 "👉 " + t("Open your page here: {link}", lang,
                          link=player_link(person[1], lang)),
                 "🎱 " + t("Wait for your bingo card.", lang)]
        st.code("\n".join(lines), language=None, wrap_lines=True)


def card_photos(paid):
    """Host view: read, check and fix every player's cards."""
    st.header("Player cards", anchor=False)
    counts = {p[0]: count_items(p[0]) for p in paid}
    total = sum(p[5] for p in paid)
    st.text(f"Cards ready for automatic marking: "
            f"{sum(ok for _, ok in counts.values())} of {total}")
    if current_game() is not None:
        st.caption("Cards are locked while a game is being played.")
        return
    unread = [i for (i,) in run("SELECT id FROM photos WHERE id NOT IN "
                                "(SELECT photo_id FROM mycards WHERE photo_id NOT NULL)")]
    if unread and st.button(f"Read all new photos ({len(unread)})", type="primary"):
        bar = st.progress(0.0, "Reading photos. Please keep this page open.")
        for done, photo_id in enumerate(unread, 1):
            read_photo(photo_id)
            bar.progress(done / len(unread), f"Read {done} of {len(unread)} photos")
        st.rerun()
    people = sorted(paid, key=lambda p: counts[p[0]][1] >= p[5])  # unfinished first
    names = {p[0]: f"{p[2]} ({counts[p[0]][1]} of {p[5]} cards ready)" for p in people}
    chosen = st.selectbox("Player's cards to check", list(names),
                          format_func=lambda i: names.get(i, "Removed"))
    qty = next((p[5] for p in paid if p[0] == chosen), 0)
    if qty:
        edit_cards(chosen, qty)


def message_form():
    with st.form("message"):
        st.subheader("Message to all players", anchor=False)
        message = clean(st.text_input("Message", get("message"), max_chars=150,
                                      placeholder="5-minute break! Next game at 8:00"))
        st.caption("Shows on every phone within seconds. Leave it empty to remove it.")
        if st.form_submit_button("Update message"):
            put("message", message)
            st.rerun()


def app_link():
    """This app's address, or a placeholder when Streamlit doesn't tell us."""
    url = getattr(st.context, "url", None) or ""
    return re.sub(r"(/~/.*|[?#].*|/+)$", "", url) or "[your link]"


def winners_tab():
    results = get_results()
    paid = set(json.loads(get("paid_out", "[]")))
    if not results:
        st.info("Winners appear here after each game.")
    else:
        owed = []
        st.header("Prizes to give", anchor=False)
        for game, done in sorted(results.items()):
            share = share_of(done["prize"], done["winners"])
            for i, (card_id, name) in enumerate(done["winners"]):
                key = f"{game}:{i}"
                card = f", card {card_id}" if card_id else ""
                given = st.checkbox(f"{GAMES[game][0]}: {plain(name)}{card}"
                                    + (f", {plain(share)}" if share else ""),
                                    key in paid, key=f"give{key}")
                if given != (key in paid):
                    put("paid_out", json.dumps(sorted(paid ^ {key})))
                    st.rerun()
                if not given and share:
                    owed.append(share)
        st.text(f"Still to give: {list_prizes(owed) or 'nothing'}")
        st.caption("Tick each prize after you give it. Players can't see these ticks.")

    st.header("Messages to send", anchor=False)
    st.caption("Tap the copy button, then paste in your group chat.")
    lang = st.selectbox("Message language", list(LANGUAGES), format_func=LANGUAGES.get)
    link = app_link() + ("" if lang == "tl" else f"/?lang={lang}")
    prizes = list_prizes(get_prizes())
    methods = [m for m in QR_METHODS if any(pay_info(m))] + [CASH]
    sponsors = get("sponsors")
    lines = [f"🎉 {get('title', TITLE)}", get("when") and f"📅 {get('when')}",
             "🎱 " + t("{n} games: 2 blackouts and {others} consolation games", lang,
                      n=len(GAMES), others=len(GAMES) - 2),
             prizes and "🏆 " + t("Prizes: {prizes}", lang, prizes=prizes),
             "🎟️ " + t("{amount} per card. Pay by {methods}", lang, amount=pesos(PRICE),
                       methods=", ".join(methods)),
             sponsors and "💚 " + t("Thank you to our sponsors: {names}", lang,
                                   names=sponsors),
             "👉 " + t("Register here: {link}", lang, link=link)]
    st.code("\n".join(x for x in lines if x), language=None, wrap_lines=True)
    if results:
        lines = ["🏆 " + t("Winners of {title}", lang, title=get("title", TITLE))]
        for game, done in sorted(results.items()):
            names = " & ".join(n + (f" (card {c})" if c else "")
                                 for c, n in done["winners"])
            lines.append(f"{GAMES[game][0]}: {names}"
                         + (f", {done['prize']}" if done["prize"] else ""))
        if sponsors:
            lines.append("💚 " + t("Thank you to our sponsors: {names}", lang,
                                  names=sponsors))
        st.code("\n".join(lines), language=None, wrap_lines=True)


def setup_tab():
    is_open = get("open") == "yes"
    st.header("Registration", anchor=False)
    st.text("Registration is OPEN" if is_open else "Registration is CLOSED")
    with st.form("details"):
        title = clean(st.text_input("Event name", get("title", TITLE),
                                    max_chars=60))
        when = clean(st.text_input("Date and time (optional)", get("when"), max_chars=60,
                                   placeholder="Dec 31, 7:00 PM"))
        video = st.text_input("Live video link (optional)", get("video"), max_chars=300,
                              placeholder="https://facebook.com/...").strip()
        st.caption("A Facebook Live, Zoom or Meet link lets players at home watch the "
                   "tambiolo.")
        mode = st.radio("Cards used", [PRINTED, DIGITAL], index=int(is_digital()))
        if st.form_submit_button("Save details"):
            if mode != get("mode", PRINTED) and current_game() is not None:
                st.error("Finish the game being drawn before you change the cards.")
            elif video and not re.fullmatch(r"https://[^\s/]+\.\S+", video):
                st.error("The video link needs to start with https://")
            else:
                put("when", when)
                put("video", video)
                put("title", title or TITLE)
                set_mode(mode)
                st.rerun()
    if st.button("Close registration" if is_open else "Open registration",
                 type="primary"):
        put("open", "no" if is_open else "yes")
        st.rerun()

    st.header("Big screen", anchor=False)
    st.caption("To show the draw on a TV or projector, open this link there. "
               "It shows Tagalog. Add &lang=en or &lang=ilo to change it.")
    st.code(f"{app_link()}/?screen=1", language=None, wrap_lines=True)

    st.header("Payment QR codes", anchor=False)
    st.caption("Players can always choose cash. A bank or GCash option appears once you "
               "add its account name or QR.")
    for method in QR_METHODS:
        payment_form(method)

    st.header("Prizes", anchor=False)
    collected = cards_sold() * PRICE
    prizes = get_prizes()
    money = sum(cash(prize) for prize in prizes)
    donated = cash(get("sponsor_cash"))
    left = collected + donated - money
    st.text(f"From cards: {pesos(collected)}\nFrom sponsors: {pesos(donated)}\n"
            f"Cash prizes: {pesos(money)}\n"
            + (f"Left for items and other costs: {pesos(left)}" if left >= 0 else
               f"Still needed: {pesos(-left)}"))
    with st.form("sponsors"):
        names = clean(st.text_input("Sponsor names (players will see these)",
                                    get("sponsors"), max_chars=300,
                                    placeholder="Tita Baby, Kuya Jun"))
        gift = read_prize(st.text_input("Total cash from sponsors (only you see this)",
                                        get("sponsor_cash"), max_chars=20,
                                        placeholder="₱5,000"))
        if st.form_submit_button("Save sponsors"):
            if gift and not cash(gift):
                st.error("Enter the sponsor cash as an amount, like 5000. Put donated "
                         "items in the prize boxes below.")
            else:
                put("sponsors", names)
                put("sponsor_cash", gift)
                st.rerun()
    st.caption("Type anything, like Electric fan or ₱500. Cash is split if there's a "
               "tie. For items, you decide.")
    with st.form("prizes"):
        entered = [read_prize(st.text_input(g[0], prizes[i], max_chars=80,
                                            placeholder="Electric fan or ₱500",
                                            key=f"prize{i}"))
                   for i, g in enumerate(GAMES)]
        if st.form_submit_button("Save prizes"):
            put("prizes", json.dumps(entered))
            st.rerun()

    st.header("Backup", anchor=False)
    st.caption("Free hosting can lose data when it restarts. Download a backup after "
               "you confirm players and after each game. It holds phone numbers "
               "and card photos, so keep it private.")
    if st.button("Prepare backup"):  # photos make this too big to build every time
        data = {t: run(f"SELECT * FROM {t}") for t in TABLES}
        st.download_button("Download backup", json.dumps(data), "bingo-backup.json",
                           "application/json", on_click="ignore")
    with st.form("restore", clear_on_submit=True):
        backup = st.file_uploader("Restore bingo-backup.json", type="json")
        sure = st.checkbox("Yes, replace everything with this backup")
        if st.form_submit_button("Restore backup"):
            if backup is None or not sure:
                st.error("Choose the file and tick the box.")
            elif restore(backup.getvalue()):
                st.rerun()
            else:
                st.error("That isn't a backup from this app. Nothing was changed.")

    st.header("New event", anchor=False)
    with st.form("reset"):
        sure = st.checkbox("Yes, delete all players, cards, photos and results")
        if st.form_submit_button("Start a new event") and sure:
            for table in TABLES.keys() - {"settings"}:
                run(f"DELETE FROM {table}")
            for key in ("current", "last_game", "paid_out", "message", "sponsors",
                        "sponsor_cash"):
                put(key, "")
            put("paid_out", "[]")
            put("open", "no")
            st.rerun()


def payment_form(method):
    details, picture = pay_info(method)
    with st.form(f"pay_{method}", clear_on_submit=False):
        st.subheader(method, anchor=False)
        details = clean(st.text_input("Account name and number", details, max_chars=80,
                                      key=f"info_{method}"))
        if picture:
            st.image(picture, width=160)
        upload = st.file_uploader("QR picture", type=["png", "jpg", "jpeg", "webp"],
                                  key=f"file_{method}")
        remove = st.checkbox("Remove this QR", key=f"drop_{method}") if picture else False
        if st.form_submit_button(f"Save {method}"):
            if upload and not remove:
                image = open_picture(upload, 1200)
                if image is None:
                    st.error("That picture couldn't be opened. Try a screenshot of it.")
                    return
                out = io.BytesIO()
                image.save(out, "PNG")
                put(f"qr_{method}", base64.b64encode(out.getvalue()).decode())
            elif remove:
                put(f"qr_{method}", "")
            put(f"info_{method}", details)
            st.rerun()


def restore(raw):
    """Replace all data in one step, so a bad file changes nothing."""
    try:
        data = json.loads(raw)
        with connect() as con, con:
            for table in TABLES:
                con.execute(f"DELETE FROM {table}")
                width = len(con.execute(f"PRAGMA table_info({table})").fetchall())
                for row in (data.get(table, []) if table in ("photos", "claims", "mycards")
                            else data[table]):
                    row = row + [""] * (width - len(row))  # older backups are narrower
                    marks = ",".join("?" * len(row))
                    con.execute(f"INSERT INTO {table} VALUES ({marks})", row)
        return True
    except (ValueError, KeyError, TypeError, sqlite3.Error):
        return False


def host_page():
    st.session_state.lang = "en"
    st.title("Bingo host", anchor=False)
    try:
        pin = str(st.secrets["HOST_PIN"])
    except (KeyError, FileNotFoundError):
        pin = ""
    if not pin:
        st.error("No host PIN is set. Add this to your app's Secrets, then reload:")
        st.code('HOST_PIN = "choose-a-long-pin"', language="toml")
        return
    if not st.session_state.get("is_host"):
        with st.form("login"):
            entered = st.text_input("Host PIN", type="password")
            if st.form_submit_button("Log in"):
                if hmac.compare_digest(entered.encode(), pin.encode()):
                    st.session_state.is_host = True
                    st.rerun()
                time.sleep(2)  # slows down anyone trying to guess the PIN
                st.error("Wrong PIN.")
        return
    draw, players, prizes, settings = st.tabs(["Draw", "Players", "Winners", "Setup"])
    with draw:
        draw_tab()
        message_form()
    with players:
        players_tab()
    with prizes:
        winners_tab()
    with settings:
        setup_tab()


# ---------------------------------------------------------------- design

STYLE = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Bungee&family=Nunito:wght@500;700;800&display=swap');
.stApp { --red:#d12f3a; --cream:#fffaf0; --gold:#ffc42e; --ink:#143524; --sea:#0a7f86;
  background:#1f6b45; color:var(--ink); color-scheme:light; }
[data-testid="stHeader"] { background:transparent; }
.stApp [data-testid="stMainBlockContainer"] { position:relative; max-width:640px;
  width:calc(100% - 20px); box-sizing:border-box; margin:60px auto 40px;
  padding:78px 20px 32px; background:var(--cream); border-radius:18px; }
/* Banderitas */
[data-testid="stMainBlockContainer"]::before { content:""; position:absolute; top:-8px;
  left:-10px; right:-10px; height:58px; background:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='176' height='58'%3E%3Cpath d='M0 5h176' stroke='%23143524' stroke-width='4'/%3E%3Cpath d='M4 6h36L22 52z' fill='%23d12f3a'/%3E%3Cpath d='M48 6h36L66 52z' fill='%23ffc42e'/%3E%3Cpath d='M92 6h36l-18 46z' fill='%230a7f86'/%3E%3Cpath d='M136 6h36l-18 46z' fill='%23f07f2e'/%3E%3C/svg%3E") 0 0/176px 58px repeat-x; }
.stApp h1,.stApp h2,.stApp h3 { color:var(--ink); overflow-wrap:anywhere; }
.stApp h1 { font:400 clamp(1.55rem,7vw,2.5rem)/1.12 'Bungee',Impact,sans-serif;
  color:var(--red); text-align:center; }
.stApp h2 { font:400 1.35rem/1.15 'Bungee',Impact,sans-serif; }
.stApp h3 { font:800 1.25rem/1.25 'Nunito',sans-serif; }
.stApp p,.stApp label,.stApp input,.stApp button,.stApp [data-testid="stText"],
.stApp .game,.stApp .pay { font-family:'Nunito',sans-serif; }
.stApp [data-testid="stMain"] label p,.stApp [data-testid="stText"],
.stApp [data-testid="stAlert"] p { color:var(--ink); font-weight:700; }
.stApp [data-testid="stText"] { white-space:pre-wrap; overflow-wrap:anywhere; }
.stApp [data-testid="stText"] * { color:inherit; font:inherit; }
.stApp [data-testid="stCaptionContainer"],.stApp [data-testid="stCaptionContainer"] p {
  color:#435a4a; opacity:1; font-size:.95rem; }
.stApp [data-testid="stTabs"] [role="tab"],.stApp [data-testid="stTabs"] [role="tab"] * {
  color:var(--ink); opacity:1; font-weight:800; font-size:1rem; }
.stApp [data-testid="stTabs"] [role="tab"][aria-selected="true"] * { color:var(--red); }
.stApp [data-testid="stForm"] { background:#fff; border:2px solid #bdd2bb; border-radius:14px; }
.stApp [data-testid="stMain"] [data-baseweb="input"],
.stApp [data-testid="stMain"] [data-baseweb="base-input"],
.stApp [data-testid="stMain"] [data-baseweb="select"] > div,
.stApp [data-testid="stMain"] [data-testid="stNumberInputContainer"],
.stApp [data-testid="stMain"] [data-testid="stNumberInputContainer"] button,
.stApp [data-testid="stMain"] [data-testid="stSelectbox"] [role="group"],
.stApp [data-testid="stMain"] [data-testid="stSelectbox"] button,
.stApp [data-testid="stMain"] [data-baseweb="textarea"],
.stApp [data-testid="stMain"] textarea,
.stApp [data-testid="stMain"] input { background-color:#fff; color:var(--ink);
  -webkit-text-fill-color:var(--ink); caret-color:var(--ink); }
.stApp [data-testid="stMain"] input { font-size:1.1rem; }
.stApp [data-testid="stMain"] input::placeholder { color:#5d7364;
  -webkit-text-fill-color:#5d7364; opacity:1; }
.stApp [data-testid="stMain"] [data-baseweb="select"] * { color:var(--ink); }
.stApp [data-testid="stAlertContainer"] { background:#ffeab0; color:var(--ink); }
.stApp [data-testid="stMain"] .stButton button,
.stApp [data-testid="stMain"] .stDownloadButton button,
.stApp [data-testid="stMain"] .stLinkButton a,
.stApp [data-testid="stMain"] .stFormSubmitButton button { background:var(--gold);
  color:var(--ink); border:2px solid var(--ink); border-radius:12px; min-height:48px;
  padding:6px 20px; }
.stApp [data-testid="stMain"] .stLinkButton a * { color:var(--ink); font-weight:800; }
.stApp [data-testid="stCode"],.stApp [data-testid="stCode"] pre { background:#fff; }
.stApp [data-testid="stCode"] * { color:var(--ink); }
.stApp [data-testid="stMain"] button p { font-weight:800; }
.stApp [data-testid="stMain"] .stButton button[kind="primary"],
.stApp [data-testid="stMain"] .stFormSubmitButton button[kind="primaryFormSubmit"] {
  background:var(--red); color:#fff; }
.stApp [data-testid="stMain"] .stButton button[kind="primary"] *,
.stApp [data-testid="stMain"] .stFormSubmitButton button[kind="primaryFormSubmit"] * { color:#fff; }
.stApp [data-testid="stMain"] button:disabled { opacity:.45; }
.stApp [data-testid="stMain"] button:focus-visible { outline:3px solid var(--sea);
  outline-offset:2px; }
.stApp [data-testid="stFileUploaderDropzone"] { background:#fff; }
.stApp [data-testid="stFileUploaderFile"],.stApp [data-testid="stFileChip"] { background:#e1eedf; }
.stApp [data-testid="stFileUploader"] section * { color:var(--ink); }
.stApp [data-testid="stFileUploaderDropzone"] button { background:var(--gold); }
.stApp [data-testid="stImage"] img { border-radius:12px; border:2px solid #bdd2bb; }
.stApp [data-testid="stMain"] [data-testid="stButtonGroup"] button { background:#fff;
  color:var(--ink); border:2px solid var(--ink); min-height:42px; }
.stApp [data-testid="stMain"] [data-testid="stButtonGroup"] button * { color:var(--ink); }
.stApp [data-testid="stMain"] [data-testid="stButtonGroup"] button[aria-checked="true"],
.stApp [data-testid="stMain"] [data-testid="stButtonGroup"] button[kind$="Active"] {
  background:var(--ink); }
.stApp [data-testid="stMain"] [data-testid="stButtonGroup"] button[aria-checked="true"] *,
.stApp [data-testid="stMain"] [data-testid="stButtonGroup"] button[kind$="Active"] * { color:#fff; }
/* After registering */
.stApp .yes,.stApp .code { display:flex; flex-direction:column; align-items:center;
  text-align:center; border-radius:16px; padding:20px 14px; margin-bottom:14px;
  font-family:'Nunito',sans-serif; }
.stApp .yes { background:#1f6b45; color:#fff; }
.stApp .yes b { width:52px; height:52px; border-radius:50%; background:#fff; color:#1f6b45;
  font-size:2rem; line-height:52px; margin-bottom:10px; }
.stApp .yes strong { font:400 clamp(1.6rem,7.4vw,2.4rem)/1.1 'Bungee',Impact,sans-serif; }
.stApp .yes span { font-size:1.3rem; font-weight:800; line-height:1.3; margin-top:8px; }
.stApp .code { background:var(--gold); color:var(--ink); border:4px dashed var(--ink); }
.stApp .code span { font-size:1.1rem; font-weight:800; }
.stApp .code b { font:400 clamp(2.4rem,12.5vw,4rem)/1.2 'Bungee',Impact,sans-serif;
  letter-spacing:.06em; margin-right:-.06em; user-select:all; }
.stApp .code em { font-style:normal; font-weight:700; line-height:1.35; }
.stApp ol.steps { list-style:none; margin:0 0 14px; padding:0; font-family:'Nunito',sans-serif; }
.stApp ol.steps li { display:flex; gap:12px; align-items:center; margin:0 0 8px; padding:10px 12px;
  border-radius:12px; background:#e1eedf; color:var(--ink); font-size:1.08rem; font-weight:700; }
.stApp ol.steps b { flex:none; width:32px; height:32px; line-height:32px; border-radius:50%;
  text-align:center; background:#fff; }
.stApp ol.steps .done b { background:#1f6b45; color:#fff; }
.stApp ol.steps .now { background:#fff; outline:3px solid var(--red); outline-offset:-3px; }
.stApp ol.steps .now b { background:var(--red); color:#fff; }
.stApp ol.steps i { font-style:normal; font-size:.85rem; font-weight:800; background:var(--red);
  color:#fff; border-radius:99px; padding:2px 10px; white-space:nowrap; }
/* Checking a card's numbers: always five across, even on a phone */
.stApp [class*="st-key-grid"] { background:var(--ink); border-radius:14px; padding:8px; gap:5px; }
.stApp [class*="st-key-grid"] [data-testid="stHorizontalBlock"] { flex-wrap:nowrap; gap:5px; }
.stApp [class*="st-key-grid"] [data-testid="stColumn"] { min-width:0; width:20%; flex:1 1 0; }
.stApp [class*="st-key-grid"] [data-testid="stNumberInput"] button,
.stApp [class*="st-key-grid"] [data-testid="InputInstructions"] { display:none; }
.stApp [data-testid="stMain"] [class*="st-key-grid"] input { text-align:center; font-weight:800;
  font-size:1.35rem; padding:10px 0; }
.stApp [data-testid="stMain"] [class*="st-key-grid"] input:placeholder-shown { background:#ffc9c9; }
.stApp .head { font:400 1.4rem/1.5 'Bungee',Impact,sans-serif; color:var(--gold); text-align:center; }
.stApp .head.star { line-height:44px; }
.stApp [class*="st-key-grid"] [data-testid="stMarkdownContainer"] { margin-bottom:0; }
/* Bingo card */
.stApp .card { display:grid; grid-template-columns:repeat(5,1fr); gap:4px; max-width:360px;
  margin:0 auto 14px; padding:8px; background:var(--ink); border-radius:14px;
  font-family:'Nunito',sans-serif; text-align:center; }
.stApp .card b { font:400 1.4rem/1.5 'Bungee',Impact,sans-serif; color:var(--gold); }
.stApp .card span { box-sizing:border-box; aspect-ratio:1; display:grid;
  place-items:center; background:#fff; color:var(--ink); font-weight:800; font-size:1.3rem;
  border-radius:7px; border:4px solid #fff; }
.stApp .card .want { border-color:var(--gold); }
.stApp .card .hit { background:radial-gradient(circle,var(--red) 62%,#fff 65%); color:#fff; }
/* Balls */
.stApp .balls { display:flex; align-items:center; gap:14px; margin:4px 0 12px; }
.stApp .ball { width:92px; height:92px; flex:none; border-radius:50%; background:#fff;
  border:9px solid var(--red); box-sizing:border-box; display:flex; flex-direction:column;
  align-items:center; justify-content:center; font:400 1.9rem/1 'Bungee',Impact,sans-serif;
  color:var(--ink); }
.stApp .ball small { font-size:.95rem; line-height:1.1; }
.stApp .before { display:flex; flex-wrap:wrap; gap:6px; }
.stApp .before i { font:800 1rem 'Nunito',sans-serif; color:var(--ink); background:#e1eedf;
  border-radius:99px; padding:4px 10px; }
.stApp .board { display:grid; grid-template-columns:repeat(16,1fr); gap:2px;
  font:700 clamp(.62rem,2.7vw,.85rem)/1 'Nunito',sans-serif; text-align:center; margin-bottom:8px; }
.stApp .board > * { padding:6px 0; border-radius:4px; background:#e1eedf; color:#4a6152; }
.stApp .board b { background:var(--ink); color:var(--gold); }
.stApp .board .hit { background:var(--red); color:#fff; }
/* Game shapes */
.stApp .mini { display:grid; grid-template-columns:repeat(5,1fr); gap:2px; width:64px;
  height:64px; flex:none; }
.stApp .mini i { background:#d9e7d6; border-radius:2px; }
.stApp .mini .on { background:var(--red); }
.stApp .now,.stApp .game { display:flex; gap:14px; align-items:center; }
.stApp .now { background:#e1eedf; border-radius:14px; padding:14px; margin-bottom:14px; }
.stApp .now .mini { width:84px; height:84px; }
.stApp .now .mini i:not(.on) { background:#fff; }
.stApp .now h2 { padding:0 0 4px; }
.stApp .now p,.stApp .game p { margin:0; color:var(--ink); }
.stApp .game { padding:8px 0; border-bottom:1px solid #d9e7d6; }
/* Payment and winners */
.stApp .pay { display:flex; flex-direction:column; align-items:center; background:var(--sea);
  color:#fff; border-radius:14px; padding:12px; margin-bottom:16px; font-weight:700; }
.stApp .pay b { font-size:2.2rem; line-height:1.15; color:#fff; }
.stApp [class*="st-key-winner_"] { background:var(--red); border-radius:14px; padding:18px;
  box-sizing:border-box; }
.stApp [class*="st-key-winner_"] h3 { color:var(--gold); text-align:center; padding:0;
  font:400 1.7rem 'Bungee',Impact,sans-serif; }
.stApp [class*="st-key-winner_"] [data-testid="stElementContainer"],
.stApp [class*="st-key-winner_"] [data-testid="stText"] { width:100%; }
.stApp [class*="st-key-winner_"] [data-testid="stText"] { color:#fff; text-align:center;
  font-size:1.15rem; }
</style>
"""

SCREEN_STYLE = """<style>
.stApp [data-testid="stMainBlockContainer"] { max-width:1500px; padding:70px 36px 28px; margin-top:40px; }
.stApp h1 { font-size:clamp(1.6rem,3.3vw,3.4rem); padding:0; }
.stApp .screen { display:grid; grid-template-columns:minmax(300px,1fr) 2.1fr; gap:28px; align-items:center; }
.stApp .screen .now h2 { font-size:1.7rem; }
.stApp .screen .now p { font-size:1.25rem; }
.stApp .screen .balls { flex-direction:column; }
.stApp .screen .ball { width:210px; height:210px; border-width:18px; font-size:5rem; }
.stApp .screen .ball small { font-size:2rem; }
.stApp .screen .before i { font-size:1.5rem; padding:6px 16px; }
.stApp .screen .board { font-size:clamp(.8rem,1.9vw,2rem); gap:5px; }
.stApp .screen .board > * { padding:.62em 0; border-radius:8px; }
.stApp [data-testid="stText"] { font-size:1.4rem; }
@media (max-width:800px) { .stApp .screen { grid-template-columns:1fr; } }
</style>"""

st.set_page_config(page_title="Bingo Bonanza", page_icon="🎱")
html(re.sub(r"\n\s*\n", "\n", STYLE))
setup()
if "host" in st.query_params:
    host_page()
elif "screen" in st.query_params:
    html(SCREEN_STYLE)
    read_language()
    st.title(get("title", TITLE), anchor=False)
    screen_page()
else:
    player_page()

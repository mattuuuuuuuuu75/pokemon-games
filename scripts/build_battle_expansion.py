import os
import io
import csv
import json
import unicodedata
import subprocess
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
from PIL import Image, ImageFilter

PROJECT_ROOT = r"c:\Users\mattu\Documents\MyProjects\pokemon-games"
SPRITES_DIR = os.path.join(PROJECT_ROOT, "assets", "sprites")
CRIES_DIR = os.path.join(PROJECT_ROOT, "assets", "audio", "cries")
DATA_DIR = os.path.join(PROJECT_ROOT, "assets", "data")
RAW_CACHE = os.path.join(PROJECT_ROOT, "scripts", "_raw_cache")

for d in [SPRITES_DIR, CRIES_DIR, DATA_DIR, RAW_CACHE]:
    os.makedirs(d, exist_ok=True)

# Import existing MAIN_75 and EXTRA_UNIQUE from build_pokemon_assets so IDs/cards match 100%
import sys
sys.path.insert(0, os.path.join(PROJECT_ROOT, "scripts"))
from build_pokemon_assets import MAIN_75, EXTRA_UNIQUE

# ==============================================================================
# Additional ~132 Beloved Pokemon across Gen 1 - Gen 9 (Total -> ~250 Pokemon!)
# Covers:
# - All major Legendary, Mythical, Ultra Beast & Paradox Pokemon
# - All 27 Starters & All 27 Final Starter Evolutions
# - All Pseudo-Legendaries (600族) & Anime / Fan-Favorite Aces & Cute Mascots
# ==============================================================================
NEW_DEX_IDS = [
    # Gen 1: Final starters already in MAIN_75 (3,6,9). Add Legendary Birds + Iconic Aces
    18, 38, 59, 65, 76, 91, 123, 125, 126, 142, 144, 145, 146,
    # Gen 2: Final Starters + Legendary Beasts + Favorites
    154, 157, 160, 181, 184, 195, 212, 214, 227, 242, 243, 244,
    # Gen 3: Final Starters + Weather Trio + Eon Duo + Regi Trio + Deoxys + Aces
    254, 257, 260, 286, 306, 330, 334, 350, 359, 377, 378, 379, 380, 381, 382, 383, 386,
    # Gen 4: Final Starters + Lake Trio + Heatran/Regigigas/Cresselia/Manaphy + Aces
    389, 392, 395, 405, 407, 466, 467, 468, 473, 475, 479, 480, 481, 482, 485, 486, 488, 490,
    # Gen 5: Final Starters + Swords of Justice + Forces of Nature + Kyurem/Keldeo/Meloetta/Genesect + Aces
    497, 500, 503, 530, 547, 553, 572, 587, 609, 612, 635, 637, 638, 639, 640, 641, 642, 645, 646, 647, 648, 649,
    # Gen 6: Final Starters + Kalos Legendaries & Mythicals + Aces
    652, 655, 663, 681, 701, 704, 706, 715, 716, 717, 718, 719, 720, 721,
    # Gen 7: Final Starters + Tapus + Necrozma + Mythicals + UBs + Aces
    724, 727, 730, 745, 760, 768, 771, 784, 785, 786, 793, 794, 798, 799, 800, 801, 802, 809,
    # Gen 8: Final Starters + Galar Legendaries + Aces
    812, 818, 823, 845, 849, 861, 865, 877, 884, 891, 893, 894, 895, 896, 897, 898, 905,
    # Gen 9: Final Starters + Treasures of Ruin + Paradox + Loyal Three + Pecharunt + Paldea Stars
    908, 911, 914, 923, 925, 934, 939, 964, 983, 987, 991, 992, 998, 1000,
    1001, 1002, 1003, 1004, 1005, 1006, 1009, 1010, 1014, 1015, 1016, 1018, 1021, 1023, 1025,
]

# Paradox & Ultra Beast Dex IDs (treated as special/legend-tier alongside official is_legendary/is_mythical)
SPECIAL_LEGEND_TIER_DEX = {
    793, 794, 798, 799,  # Ultra Beasts
    987, 991, 992, 1005, 1006, 1009, 1010, 1021, 1023,  # Paradox Aces
}

SESSION = requests.Session()

def fetch_cached(url, cache_name):
    p = os.path.join(RAW_CACHE, cache_name)
    if os.path.exists(p) and os.path.getsize(p) > 200:
        with open(p, "rb") as f:
            return f.read()
    for _ in range(4):
        r = SESSION.get(url, timeout=25)
        if r.status_code == 200 and len(r.content) > 200:
            with open(p, "wb") as f:
                f.write(r.content)
            return r.content
    raise RuntimeError(f"Failed to download {url}")

def trim_and_pad_rgba(raw_png_bytes, out_size=230):
    im = Image.open(io.BytesIO(raw_png_bytes)).convert("RGBA")
    bbox = im.getbbox()
    if bbox:
        im = im.crop(bbox)
    w, h = im.size
    target = int(out_size * 0.88)
    scale = min(target / max(1, w), target / max(1, h))
    nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
    resized = im.resize((nw, nh), Image.Resampling.LANCZOS)

    canvas = Image.new("RGBA", (out_size, out_size), (0, 0, 0, 0))
    ox = (out_size - nw) // 2
    oy = (out_size - nh) // 2

    alpha = resized.split()[3]
    shadow = Image.new("RGBA", (nw, nh), (0, 0, 0, 155))
    shadow.putalpha(alpha.point(lambda a: int(a * 0.55)))
    sh_canvas = Image.new("RGBA", (out_size, out_size), (0, 0, 0, 0))
    sh_canvas.paste(shadow, (ox, min(out_size - nh, oy + max(3, out_size // 50))))
    sh_canvas = sh_canvas.filter(ImageFilter.GaussianBlur(radius=max(2, out_size // 48)))
    canvas = Image.alpha_composite(canvas, sh_canvas)
    canvas.paste(resized, (ox, oy), resized)
    return canvas

def convert_ogg_to_mp3(ogg_bytes, mp3_path):
    if os.path.exists(mp3_path) and os.path.getsize(mp3_path) > 500:
        return
    tmp_ogg = mp3_path + ".tmp.ogg"
    with open(tmp_ogg, "wb") as f:
        f.write(ogg_bytes)
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-i", tmp_ogg,
            "-af", "loudnorm=I=-16:TP=-1.5:LRA=11,apad=pad_dur=0.08",
            "-ar", "24000", "-ac", "1", "-b:a", "48k", mp3_path
        ],
        check=True
    )
    os.remove(tmp_ogg)

def ensure_pokemon_asset(dex_id):
    sp_path = os.path.join(SPRITES_DIR, f"dex_{dex_id}.webp")
    cry_path = os.path.join(CRIES_DIR, f"dex_{dex_id}.mp3")
    if not (os.path.exists(sp_path) and os.path.getsize(sp_path) > 500):
        art_url = f"https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/other/official-artwork/{dex_id}.png"
        png_bytes = fetch_cached(art_url, f"art_{dex_id}.png")
        sp_img = trim_and_pad_rgba(png_bytes, out_size=230)
        sp_img.save(sp_path, "WEBP", quality=84, method=6)
    if not (os.path.exists(cry_path) and os.path.getsize(cry_path) > 500):
        cry_url = f"https://raw.githubusercontent.com/PokeAPI/cries/main/cries/pokemon/latest/{dex_id}.ogg"
        ogg_bytes = fetch_cached(cry_url, f"cry_{dex_id}.ogg")
        convert_ogg_to_mp3(ogg_bytes, cry_path)
    return dex_id

# ==============================================================================
# 18 Official Pokemon Types Metadata (100% Hiragana/Katakana!)
# ==============================================================================
TYPE_ID_TO_KEY = {
    1: "normal",
    2: "fighting",
    3: "flying",
    4: "poison",
    5: "ground",
    6: "rock",
    7: "bug",
    8: "ghost",
    9: "steel",
    10: "fire",
    11: "water",
    12: "grass",
    13: "electric",
    14: "psychic",
    15: "ice",
    16: "dragon",
    17: "dark",
    18: "fairy",
}

BATTLE_TYPES = {
    "normal":   {"label": "⭐ノーマル",   "emoji": "⭐", "color": "#d97706", "fx": "#fcd34d", "strong": [],                                       "weak": ["rock", "steel"],                                   "immune": ["ghost"]},
    "fire":     {"label": "🔥ほのお",     "emoji": "🔥", "color": "#ea580c", "fx": "#fb923c", "strong": ["grass", "ice", "bug", "steel"],         "weak": ["fire", "water", "rock", "dragon"],                 "immune": []},
    "water":    {"label": "💧みず",       "emoji": "💧", "color": "#0284c7", "fx": "#38bdf8", "strong": ["fire", "ground", "rock"],               "weak": ["water", "grass", "dragon"],                        "immune": []},
    "electric": {"label": "⚡でんき",     "emoji": "⚡", "color": "#ca8a04", "fx": "#fde047", "strong": ["water", "flying"],                      "weak": ["electric", "grass", "dragon"],                     "immune": ["ground"]},
    "grass":    {"label": "🌿くさ",       "emoji": "🌿", "color": "#16a34a", "fx": "#4ade80", "strong": ["water", "ground", "rock"],              "weak": ["fire", "grass", "poison", "flying", "bug", "dragon", "steel"], "immune": []},
    "ice":      {"label": "❄️こおり",     "emoji": "❄️", "color": "#0891b2", "fx": "#67e8f9", "strong": ["grass", "ground", "flying", "dragon"],  "weak": ["fire", "water", "ice", "steel"],                   "immune": []},
    "fighting": {"label": "🥋かくとう",   "emoji": "🥋", "color": "#e11d48", "fx": "#fb7185", "strong": ["normal", "ice", "rock", "dark", "steel"], "weak": ["poison", "flying", "psychic", "bug", "fairy"],   "immune": ["ghost"]},
    "poison":   {"label": "☠️どく",       "emoji": "☠️", "color": "#9333ea", "fx": "#c084fc", "strong": ["grass", "fairy"],                       "weak": ["poison", "ground", "rock", "ghost"],               "immune": ["steel"]},
    "ground":   {"label": "🏜️じめん",     "emoji": "🏜️", "color": "#b45309", "fx": "#fbbf24", "strong": ["fire", "electric", "poison", "rock", "steel"], "weak": ["grass", "bug"],                              "immune": ["flying"]},
    "flying":   {"label": "🪽ひこう",     "emoji": "🪽", "color": "#0284c7", "fx": "#bae6fd", "strong": ["grass", "fighting", "bug"],             "weak": ["electric", "rock", "steel"],                       "immune": []},
    "psychic":  {"label": "🔮エスパー",   "emoji": "🔮", "color": "#c026d3", "fx": "#f0abfc", "strong": ["fighting", "poison"],                   "weak": ["psychic", "steel"],                                "immune": ["dark"]},
    "bug":      {"label": "🐞むし",       "emoji": "🐞", "color": "#65a30d", "fx": "#bef264", "strong": ["grass", "psychic", "dark"],             "weak": ["fire", "fighting", "poison", "flying", "ghost", "steel", "fairy"], "immune": []},
    "rock":     {"label": "🪨いわ",       "emoji": "🪨", "color": "#78716c", "fx": "#d6d3d1", "strong": ["fire", "ice", "flying", "bug"],         "weak": ["fighting", "ground", "steel"],                     "immune": []},
    "ghost":    {"label": "👻ゴースト",   "emoji": "👻", "color": "#6d28d9", "fx": "#a78bfa", "strong": ["psychic", "ghost"],                     "weak": ["dark"],                                            "immune": ["normal"]},
    "dragon":   {"label": "🐉ドラゴン",   "emoji": "🐉", "color": "#4338ca", "fx": "#818cf8", "strong": ["dragon"],                               "weak": ["steel"],                                           "immune": ["fairy"]},
    "dark":     {"label": "🌙あく",       "emoji": "🌙", "color": "#334155", "fx": "#94a3b8", "strong": ["psychic", "ghost"],                     "weak": ["fighting", "dark", "fairy"],                       "immune": []},
    "steel":    {"label": "⚙️はがね",     "emoji": "⚙️", "color": "#475569", "fx": "#cbd5e1", "strong": ["ice", "rock", "fairy"],                 "weak": ["fire", "water", "electric", "steel"],              "immune": []},
    "fairy":    {"label": "💖フェアリー", "emoji": "💖", "color": "#db2777", "fx": "#f472b6", "strong": ["fighting", "dragon", "dark"],           "weak": ["fire", "poison", "steel"],                         "immune": []},
}

def classify_move(m_row, ja_name):
    """
    Returns compact move record:
    [name, typeKey, catCode ('P'|'S'|'T'), power, accuracy (None = sure-hit!), maxUses, effectCode, priority]
    """
    mid = int(m_row["id"])
    tkey = TYPE_ID_TO_KEY.get(int(m_row["type_id"]), "normal")
    dcls = m_row["damage_class_id"]  # '1'=status, '2'=physical, '3'=special
    cat = "P" if dcls == "2" else ("S" if dcls == "3" else "T")
    raw_pow = int(m_row["power"]) if m_row["power"] else 0
    raw_acc = int(m_row["accuracy"]) if m_row["accuracy"] else None
    raw_pp = int(m_row["pp"]) if m_row["pp"] else 15
    prio = int(m_row["priority"]) if m_row["priority"] else 0
    eff = m_row["effect_id"]
    ident = m_row["identifier"]
    target_id = m_row["target_id"]

    # Map PP to kid-friendly battle uses (enough uses to have fun, limited on nukes/OHKOs/heals!)
    if raw_pp <= 5:
        max_uses = 3
    elif raw_pp <= 10:
        max_uses = 5
    elif raw_pp <= 15:
        max_uses = 8
    else:
        max_uses = 99  # Unlimited in quick match!

    # Special signature / unique moves first
    if mid == 118:  # ゆびをふる
        return [ja_name, tkey, "T", 0, None, 10, "metronome", 0]
    if mid == 144:  # へんしん
        return [ja_name, tkey, "T", 0, None, 3, "transform", 0]
    if mid == 150:  # はねる
        return [ja_name, tkey, "T", 0, None, 99, "splash", 0]

    # Status moves (cat == 'T')
    if cat == "T":
        # Heal moves
        heal_ids = {105, 135, 156, 208, 234, 235, 236, 273, 303, 355, 392, 456, 505, 581, 659, 666, 685, 816, 849}
        if mid in heal_ids or eff in ("33", "38", "133", "215"):
            return [ja_name, tkey, "T", 0, None, 4, "heal", prio]
        # Protect / Shield moves
        protect_ids = {182, 197, 364, 469, 501, 588, 596, 661, 792, 852, 908}
        if mid in protect_ids or eff == "112":
            return [ja_name, tkey, "T", 0, None, 4, "protect", 4]
        # Evasion Up (かげぶんしん / ちいさくなる)
        if mid in (104, 107) or eff in ("17", "109"):
            return [ja_name, tkey, "T", 0, None, 5, "evade_up", prio]
        # Focus / Sure-Hit Next (こころのめ / ロックオン / きあいだめ / とぎすます)
        if mid in (116, 170, 199, 673) or eff in ("48", "95"):
            return [ja_name, tkey, "T", 0, None, 5, "focus_aim", prio]
        # Whirlwind / Roar
        if mid in (18, 46) or eff == "29":
            return [ja_name, tkey, "T", 0, 90, 4, "whirlwind", -6]
        # Enemy-targeted status moves:
        if target_id in ("10", "11", "9", "6"):
            acc_val = raw_acc if (raw_acc is not None and raw_acc < 100) else 92
            if eff == "2" or mid in (47, 79, 95, 142, 147, 281, 464):  # Sleep!
                if mid == 147:  # キノコのほうし
                    acc_val = 95
                elif mid == 464:  # ダークホール
                    acc_val = 70
                return [ja_name, tkey, "T", 0, acc_val, 3, "sleep", prio]
            if eff == "68" or mid in (78, 86, 137):  # Paralysis!
                return [ja_name, tkey, "T", 0, acc_val, 5, "paralyze", prio]
            if eff in ("168", "34", "67", "85") or mid in (73, 77, 92, 139, 261):  # Burn/Poison/Leech
                return [ja_name, tkey, "T", 0, acc_val, 5, "dot", prio]
            if eff == "24" or mid in (28, 108, 134, 148, 432):  # Accuracy down!
                return [ja_name, tkey, "T", 0, acc_val, 6, "acc_down", prio]
            return [ja_name, tkey, "T", 0, acc_val, 8, "debuff", prio]

        # Self/Ally-targeted status moves: Defense vs Attack buff
        def_effs = {"12", "52", "66", "157", "207", "313"}
        def_ids = {106, 110, 111, 112, 115, 133, 151, 322, 334, 455, 538, 694, 842}
        if mid in def_ids or eff in def_effs:
            return [ja_name, tkey, "T", 0, None, 6, "def_up", prio]
        return [ja_name, tkey, "T", 0, None, 6, "atk_up", prio]

    # Damaging Moves (cat == 'P' or 'S')
    # 1. One-Hit KO moves (ぜったいれいど, じわれ, つのドリル, ハサミギロチン)
    if eff == "39" or mid in (12, 32, 90, 329):
        return [ja_name, tkey, cat, 999, 30, 2, "ohko", prio]

    # 2. Half-HP moves (いかりのまえば, しぜんのいかり, カタストロフィ)
    if mid in (162, 717, 877) or eff == "41":
        return [ja_name, tkey, cat, 0, raw_acc or 90, 5, "half_hp", prio]

    # 3. Pinch reversal moves (じたばた, きしかいせい)
    if mid in (175, 179) or eff == "100":
        return [ja_name, tkey, cat, 85, 92, 8, "pinch_atk", prio]

    # 4. Multi-hit moves (2-5 hits or 2-3 hits -> scale effective power & tag 'multi')
    multi_2_5 = {"30", "361"}  # タネマシンガン, つららばり, ロックブラスト, みずしゅりけん, みだれづき
    multi_2 = {"45", "78", "450"}  # ダブルアタック, ドラゴンアロー, ダブルウイング
    if eff in multi_2_5 or mid in (131, 140, 154, 198, 292, 331, 333, 350, 541, 594):
        eff_pow = max(62, raw_pow * 3)
        acc_val = raw_acc if (raw_acc is not None and raw_acc < 100) else 92
        return [ja_name, tkey, cat, eff_pow, acc_val, max_uses, "multi", prio]
    if eff in multi_2 or mid in (24, 41, 155, 458, 530, 544, 742, 751, 814, 818):
        eff_pow = max(70, raw_pow * 2 if mid != 818 else 85)
        acc_val = raw_acc if (raw_acc is not None and raw_acc < 100) else 92
        return [ja_name, tkey, cat, eff_pow, acc_val, max_uses, "multi", prio]
    if mid == 813:  # トリプルアクセル
        return [ja_name, tkey, cat, 95, 85, 6, "multi", prio]

    # 5. Dynamic / Weight / Speed / Fixed power moves where raw_pow == 0
    if raw_pow == 0:
        dynamic_pows = {
            216: 95,   # おんがえし
            462: 110,  # にぎりつぶす (レジギガス)
            484: 90,   # ヘビーボンバー
            535: 90,   # ヒートスタンプ
            486: 85,   # エレキボール
            360: 85,   # ジャイロボール
            447: 80,   # くさむすび
            67: 80,    # けたぐり
            68: 85,    # カウンター
            243: 85,   # ミラーコート
            368: 90,   # メタルバースト
            515: 115,  # いのちがけ
            222: 78,   # マグニチュード
            69: 75,    # ちきゅうなげ
            101: 75,   # ナイトヘッド
            82: 65,    # りゅうのいかり
            49: 55,    # ソニックブーム
        }
        raw_pow = dynamic_pows.get(mid, 72)

    # 6. Drain moves (ギガドレイン, ドレインパンチ, むねんのつるぎ, パラボラチャージ, デスウイング...)
    drain_ids = {71, 72, 138, 141, 202, 409, 532, 570, 577, 613, 668, 909}
    effect_code = "atk"
    if mid in drain_ids or eff == "4":
        effect_code = "drain"
    elif mid in (120, 153, 720, 802):  # じばく / だいばくはつ / ビックリヘッド / ミストバースト
        effect_code = "recoil"
    elif eff in ("49", "199", "254", "263") or mid in (38, 344, 394, 413, 452, 457, 528, 617, 796):
        effect_code = "recoil"
    elif mid in (871, 912):  # フレアソング, アクアステップ -> attack + boost!
        effect_code = "atk_boost"

    # 7. Accuracy calibration:
    # - Sure-hit moves (raw_acc is None or eff in ('18', '79')): stay None -> 100% never misses!
    # - Moves with raw_acc < 100 in PokeAPI: keep exact official accuracy!
    # - Moves with raw_acc == 100 in PokeAPI: calibrate honestly by power tier so high-power attacks
    #   have authentic dodge excitement while fast/light attacks are super reliable!
    sure_hit_ids = {129, 185, 233, 325, 332, 345, 351, 396, 443, 574, 675, 684, 795, 870, 893, 956}
    if raw_acc is None or eff in ("18", "79") or mid in sure_hit_ids:
        final_acc = None  # 🎯 ひっちゅう！
    elif raw_acc < 100:
        final_acc = raw_acc
    else:
        if prio > 0 or raw_pow <= 55:
            final_acc = 96
        elif raw_pow <= 84:
            final_acc = 92
        elif raw_pow <= 99:
            final_acc = 88
        elif raw_pow <= 115:
            final_acc = 83
        else:
            final_acc = 78

    return [ja_name, tkey, cat, raw_pow, final_acc, max_uses, effect_code, prio]

def main():
    # 1. Assemble unique Dex ID list preserving MAIN_75 card mappings
    card_by_dex = {r[1]: f"assets/cards/poke_{r[0]:02d}.webp" for r in MAIN_75}
    sig_move_name_by_dex = {r[1]: unicodedata.normalize("NFKC", r[7]) for r in MAIN_75}

    ordered_dex = []
    seen = set()
    for r in MAIN_75:
        if r[1] not in seen:
            ordered_dex.append(r[1]); seen.add(r[1])
    for d_id, _ in EXTRA_UNIQUE:
        if d_id not in seen:
            ordered_dex.append(d_id); seen.add(d_id)
    for d_id in NEW_DEX_IDS:
        if d_id not in seen:
            ordered_dex.append(d_id); seen.add(d_id)

    print(f"Total target playable Pokemon species: {len(ordered_dex)}")

    # 2. Ensure sprites + cries exist for all ~250 species
    print("Ensuring WebP sprites & MP3 cries for all Pokemon...")
    with ThreadPoolExecutor(max_workers=10) as pool:
        futs = {pool.submit(ensure_pokemon_asset, d): d for d in ordered_dex}
        done_cnt = 0
        for fut in as_completed(futs):
            fut.result()
            done_cnt += 1
            if done_cnt % 40 == 0 or done_cnt == len(ordered_dex):
                print(f"  Assets ready: {done_cnt}/{len(ordered_dex)}", flush=True)

    # 3. Load PokeAPI CSVs
    species_ja = {}
    with open(os.path.join(RAW_CACHE, "pokemon_species_names.csv"), encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["local_language_id"] == "1":
                species_ja[int(r["pokemon_species_id"])] = unicodedata.normalize("NFKC", r["name"])

    species_meta = {}
    with open(os.path.join(RAW_CACHE, "pokemon_species.csv"), encoding="utf-8") as f:
        for r in csv.DictReader(f):
            sid = int(r["id"])
            species_meta[sid] = {
                "gen": int(r["generation_id"] or 1),
                "is_leg": r["is_legendary"] == "1" or r["is_mythical"] == "1" or (sid in SPECIAL_LEGEND_TIER_DEX),
                "evolves_from": int(r["evolves_from_species_id"]) if r["evolves_from_species_id"] else None,
            }

    poke_types = defaultdict(list)
    with open(os.path.join(RAW_CACHE, "pokemon_types.csv"), encoding="utf-8") as f:
        for r in csv.DictReader(f):
            pid = int(r["pokemon_id"])
            if pid <= 1025:
                poke_types[pid].append((int(r["slot"]), TYPE_ID_TO_KEY.get(int(r["type_id"]), "normal")))
    for pid in list(poke_types.keys()):
        poke_types[pid] = [t for _, t in sorted(poke_types[pid])]

    poke_stats = defaultdict(dict)
    with open(os.path.join(RAW_CACHE, "pokemon_stats.csv"), encoding="utf-8") as f:
        for r in csv.DictReader(f):
            pid = int(r["pokemon_id"])
            if pid <= 1025:
                poke_stats[pid][int(r["stat_id"])] = int(r["base_stat"])

    move_ja = {}
    with open(os.path.join(RAW_CACHE, "move_names.csv"), encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["local_language_id"] == "1":
                move_ja[int(r["move_id"])] = unicodedata.normalize("NFKC", r["name"])

    raw_moves = {}
    with open(os.path.join(RAW_CACHE, "moves.csv"), encoding="utf-8") as f:
        for r in csv.DictReader(f):
            mid = int(r["id"])
            # Exclude Z-moves / Max-moves / Shadow moves (which aren't regular battle learnset moves)
            ident = r["identifier"]
            if mid >= 10000 or mid not in move_ja:
                continue
            if "--" in ident or ident.startswith("max-") or ident.startswith("g-max-"):
                continue
            # Also exclude Z-move IDs (622..658, 695..703, 719, 723..728, 755..774 are Max moves)
            if (622 <= mid <= 658) or (695 <= mid <= 703) or mid == 719 or (723 <= mid <= 728) or (755 <= mid <= 774):
                continue
            raw_moves[mid] = classify_move(r, move_ja[mid])

    # Map move Japanese name -> move ID (for matching signature moves)
    name_to_mid = {}
    for mid, rec in raw_moves.items():
        name_to_mid.setdefault(rec[0], mid)

    # Extra iconic signature moves for newly added Legendaries & Starters
    EXTRA_SIG_BY_DEX = {
        144: "れいとうビーム", 145: "かみなり", 146: "だいもんじ",
        154: "ハードプラント", 157: "ふんか", 160: "ハイドロカノン",
        243: "かみなり", 244: "せいなるほのお", 251: "リーフストーム",
        254: "リーフブレード", 257: "ブレイズキック", 260: "だくりゅう",
        380: "ミストボール", 381: "ラスターパージ", 382: "こんげんのはどう", 383: "だんがいのつるぎ", 386: "サイコブースト",
        389: "ウッドハンマー", 392: "フレアドライブ", 395: "ハイドロカノン",
        485: "マグマストーム", 486: "にぎりつぶす", 488: "みかづきのいのり", 491: "ダークホール", 492: "シードフレア", 494: "Vジェネレート",
        497: "リーフストーム", 500: "フレアドライブ", 503: "シェルブレード",
        646: "こごえるせかい", 647: "しんぴのつるぎ", 648: "いにしえのうた", 649: "テクノバスター",
        652: "ニードルガード", 655: "マジカルフレイム", 681: "キングシールド",
        716: "ジオコントロール", 717: "デスウイング", 718: "グランドフォース", 719: "ダイヤストーム", 720: "いじげんホール", 721: "スチームバースト",
        724: "かげぬい", 727: "DDラリアット", 730: "うたかたのアリア",
        800: "フォトンゲイザー", 801: "フルールカノン", 802: "シャドースチール", 809: "ダブルパンツァー",
        812: "ドラムアタック", 818: "ねらいうち", 893: "ジャングルヒール", 894: "サンダープリズン", 895: "ドラゴンエナジー", 898: "アストラルビット",
        908: "トリックフラワー", 911: "フレアソング", 914: "アクアステップ",
        964: "ジェットパンチ", 983: "ドゲザン", 998: "きょけんとつげき", 1000: "ゴールドラッシュ",
        1002: "つららおとし", 1003: "カタストロフィ", 1004: "オーバーヒート", 1018: "エレクトロビーム", 1021: "じんらい", 1025: "じゃどくのくさり",
    }
    for d_id, m_nm in EXTRA_SIG_BY_DEX.items():
        sig_move_name_by_dex.setdefault(d_id, unicodedata.normalize("NFKC", m_nm))

    # 4. Gather EVERY learnable move per target Pokemon from pokemon_moves.csv!
    target_set = set(ordered_dex)
    lvl_learn = defaultdict(dict)   # pid -> {mid: max_version_group_id}
    other_learn = defaultdict(dict) # pid -> {mid: max_version_group_id}

    print("Scanning pokemon_moves.csv for complete per-Pokemon move learnsets...")
    with open(os.path.join(RAW_CACHE, "pokemon_moves.csv"), encoding="utf-8") as f:
        for r in csv.DictReader(f):
            pid = int(r["pokemon_id"])
            if pid not in target_set:
                continue
            mid = int(r["move_id"])
            if mid not in raw_moves:
                continue
            vg = int(r["version_group_id"])
            method = r["pokemon_move_method_id"]
            if method == "1":
                if vg > lvl_learn[pid].get(mid, 0):
                    lvl_learn[pid][mid] = vg
            else:
                if vg > other_learn[pid].get(mid, 0):
                    other_learn[pid][mid] = vg

    # Special Volt Tackle for Pikachu/Pichu/Raichu (egg move 344)
    for pik in (25, 26, 172):
        if pik in target_set and 344 in raw_moves:
            lvl_learn[pik][344] = 99

    # 5. Build compact move dictionary (only moves referenced by at least 1 Pokemon, plus Metronome pool)
    used_move_ids = set()
    roster_out = []

    for idx, dex_id in enumerate(ordered_dex, 1):
        nm = species_ja.get(dex_id, f"ポケモン{dex_id}")
        meta = species_meta.get(dex_id, {"gen": 1, "is_leg": False, "evolves_from": None})
        types = poke_types.get(dex_id) or ["normal"]
        st = poke_stats.get(dex_id, {})
        bst = sum(st.values()) if st else 450
        hp_base = st.get(1, 70)
        atk_best = max(st.get(2, 75), st.get(4, 75))
        def_avg = (st.get(3, 70) + st.get(5, 70)) // 2
        spd_val = st.get(6, 75)

        is_leg = meta["is_leg"]
        if is_leg:
            cat_group = "legend"
        elif bst >= 475 or meta["evolves_from"] is not None and bst >= 450:
            cat_group = "ace"
        else:
            cat_group = "cute"

        # Kid-friendly balanced HP & Attack scaling:
        # Even cute starters have solid HP (195-210) so kids can win with their favorite cute Pokemon,
        # while Aces (215-235) and Legendaries (235-265) feel noticeably mighty!
        scaled_hp = int(round(165 + min(115, hp_base * 0.55) + (22 if is_leg else (10 if cat_group == "ace" else 4))))
        scaled_hp = max(195, min(270, scaled_hp))
        atk_mult = round(0.90 + min(0.32, atk_best / 520.0), 2)
        def_mult = round(0.88 + min(0.26, def_avg / 560.0), 2)

        # Sort moves for this Pokemon:
        # Priority order for default quick-slots & top of catalog:
        # 1) Signature move (if in MAIN_75)
        # 2) Level-up moves (latest gen & STAB/high appeal first)
        # 3) TM / Tutor / Egg moves (STAB & iconic moves first)
        sig_nm = sig_move_name_by_dex.get(dex_id)
        sig_mid = name_to_mid.get(sig_nm) if sig_nm else None
        if sig_mid and sig_mid not in lvl_learn[dex_id] and sig_mid not in other_learn[dex_id]:
            lvl_learn[dex_id][sig_mid] = 99

        lvl_ids = list(lvl_learn[dex_id].keys())
        oth_ids = [m for m in other_learn[dex_id].keys() if m not in lvl_learn[dex_id]]

        def move_appeal(mid):
            m = raw_moves[mid]
            is_sig = 1 if (sig_mid and mid == sig_mid) else 0
            is_stab = 1 if m[1] in types else 0
            pow_score = m[3] if m[3] < 500 else 130
            vg_score = lvl_learn[dex_id].get(mid, other_learn[dex_id].get(mid, 1))
            return (is_sig, vg_score >= 18, is_stab, m[2] != "T", pow_score)

        lvl_sorted = sorted(lvl_ids, key=move_appeal, reverse=True)
        oth_sorted = sorted(oth_ids, key=move_appeal, reverse=True)
        full_pool = lvl_sorted + oth_sorted

        if not full_pool:
            full_pool = [33]  # たいあたり

        # ==================================================================
        # Curate AT MOST 10 iconic, varied, kid-friendly moves per Pokemon!
        # ==================================================================
        MAX_MOVES_PER_POKEMON = 10
        curated = []

        def add_unique(mid):
            if mid and mid in raw_moves and mid not in curated and len(curated) < MAX_MOVES_PER_POKEMON:
                # Avoid duplicate move names just in case
                nm_m = raw_moves[mid][0]
                if all(raw_moves[x][0] != nm_m for x in curated):
                    curated.append(mid)
                    return True
            return False

        # 1) Signature move first!
        if sig_mid and sig_mid in full_pool:
            add_unique(sig_mid)

        # Special iconic moves if naturally learned by level-up (へんしん / はねる / ゆびをふる)
        for sp_id in (144, 150, 118):
            if sp_id in lvl_ids:
                add_unique(sp_id)

        damaging_pool = [m for m in full_pool if raw_moves[m][2] in ("P", "S")]
        status_pool = [m for m in full_pool if raw_moves[m][2] == "T"]

        # 2) Ensure each of the Pokemon's own types (primary & secondary) has reliable + strong STAB moves
        for t_own in types:
            stab_atks = [m for m in damaging_pool if raw_moves[m][1] == t_own]
            # Reliable / sure-hit / fast STAB
            stab_rel = [m for m in stab_atks if raw_moves[m][4] is None or raw_moves[m][4] >= 92 or raw_moves[m][7] > 0]
            if stab_rel:
                add_unique(stab_rel[0])
            # Strong classic STAB (power 75..100)
            stab_mid = [m for m in stab_atks if 75 <= raw_moves[m][3] <= 105]
            if stab_mid:
                add_unique(stab_mid[0])
            # Heavy / Ultimate STAB (power >= 100 or risky)
            stab_big = sorted(
                [m for m in stab_atks if raw_moves[m][3] >= 95 or raw_moves[m][6] == "ohko"],
                key=lambda m: (raw_moves[m][3] if raw_moves[m][3] < 500 else 135),
                reverse=True
            )
            if stab_big:
                add_unique(stab_big[0])

        # 3) Add 1 Sure-Hit move if available in learnset (🎯ひっちゅう for tactical anti-dodge play!)
        sure_atks = [m for m in damaging_pool if raw_moves[m][4] is None]
        if sure_atks:
            add_unique(sure_atks[0])

        # 4) Add 1 level-up OHKO move if this Pokemon famously learns one by level-up (e.g. Kyogre/Articuno ぜったいれいど, Groudon じわれ)
        lvl_ohko = [m for m in lvl_sorted if raw_moves[m][6] == "ohko"]
        if lvl_ohko and len(curated) < 8:
            add_unique(lvl_ohko[0])

        # 5) Add diverse off-type coverage attacks (distinct types so player has elemental variety!)
        covered_types = {raw_moves[m][1] for m in curated if raw_moves[m][2] != "T"}
        for m in damaging_pool:
            if len(curated) >= 8:
                break
            mt = raw_moves[m][1]
            if mt not in covered_types and raw_moves[m][3] >= 65:
                if add_unique(m):
                    covered_types.add(mt)

        # 6) Add up to 2 tactical status moves (1 heal/protect + 1 buff/evade/status)
        heal_or_prot = [m for m in status_pool if raw_moves[m][6] in ("heal", "protect")]
        if heal_or_prot and len(curated) < MAX_MOVES_PER_POKEMON:
            add_unique(heal_or_prot[0])

        tactical_st = [m for m in status_pool if raw_moves[m][6] in ("atk_up", "evade_up", "focus_aim", "sleep", "paralyze", "def_up")]
        if tactical_st and len(curated) < MAX_MOVES_PER_POKEMON:
            add_unique(tactical_st[0])

        # 7) Fill remaining slots up to MAX_MOVES_PER_POKEMON (10) from top-appeal moves
        for m in full_pool:
            if len(curated) >= MAX_MOVES_PER_POKEMON:
                break
            add_unique(m)

        all_mids = curated[:MAX_MOVES_PER_POKEMON]

        # Pick 4 distinct default quick-moves from the curated <=10 moves:
        defaults = []
        cur_damaging = [m for m in all_mids if raw_moves[m][2] in ("P", "S")]
        cur_status = [m for m in all_mids if raw_moves[m][2] == "T"]

        if sig_mid and sig_mid in all_mids:
            defaults.append(sig_mid)

        reliable = [
            m for m in cur_damaging
            if m not in defaults and (raw_moves[m][4] is None or raw_moves[m][4] >= 92 or raw_moves[m][7] > 0)
        ]
        if reliable:
            defaults.append(reliable[0])

        heavy = sorted(
            [m for m in cur_damaging if m not in defaults],
            key=lambda m: (raw_moves[m][1] in types, raw_moves[m][3] if raw_moves[m][3] < 500 else 125),
            reverse=True
        )
        for hm in heavy:
            if len(defaults) >= 3:
                break
            defaults.append(hm)

        good_status = [
            m for m in cur_status
            if m not in defaults and raw_moves[m][6] in ("transform", "metronome", "heal", "atk_up", "evade_up", "protect", "sleep", "splash")
        ]
        if good_status and len(defaults) < 4:
            defaults.append(good_status[0])

        for m in all_mids:
            if len(defaults) >= 4:
                break
            if m not in defaults:
                defaults.append(m)

        used_move_ids.update(all_mids)

        roster_out.append({
            "id": idx,
            "dexId": dex_id,
            "name": nm,
            "gen": meta["gen"],
            "types": types,
            "category": cat_group,
            "isLegend": is_leg,
            "maxHp": scaled_hp,
            "atkMult": atk_mult,
            "defMult": def_mult,
            "spd": spd_val,
            "cardImg": card_by_dex.get(dex_id),
            "spriteImg": f"assets/sprites/dex_{dex_id}.webp",
            "crySrc": f"assets/audio/cries/dex_{dex_id}.mp3",
            "defaultMoves": defaults,
            "levelMoveCount": len(all_mids),
            "moves": all_mids,
        })

    # Sort roster so MAIN_75 favorites stay easy to spot or sort by Dex ID?
    # Sorting by National Dex ID within categories or preserving Dex order makes finding Pokemon super intuitive,
    # while keeping Pikachu (#25) / Starters / Legendaries clean! Let's sort by National Dex ID, EXCEPT put Pikachu (#25) & Eevee (#133) right near the top or let UI sort by Popularity / Dex!
    # Actually keeping `ordered_dex` order (75 Main Superstars first, then Popular Crowd, then Gen 1->9 Legends & Evolutions) means kids immediately see Pikachu, Charizard, Eevee, Mewtwo, Mew, Rayquaza, Lucario, Greninja, Koraidon, Miraidon on screen 1!

    move_dict_out = {str(mid): raw_moves[mid] for mid in sorted(used_move_ids)}

    js_text = (
        "// Auto-generated Comprehensive Pokemon Stadium Battle Database\n"
        f"window.BATTLE_TYPES = {json.dumps(BATTLE_TYPES, ensure_ascii=False, separators=(',', ':'))};\n"
        f"window.BATTLE_MOVES = {json.dumps(move_dict_out, ensure_ascii=False, separators=(',', ':'))};\n"
        f"window.BATTLE_ROSTER = {json.dumps(roster_out, ensure_ascii=False, separators=(',', ':'))};\n"
    )
    out_path = os.path.join(DATA_DIR, "battle_db.js")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(js_text)

    leg_cnt = sum(1 for p in roster_out if p["isLegend"])
    ace_cnt = sum(1 for p in roster_out if p["category"] == "ace")
    cute_cnt = sum(1 for p in roster_out if p["category"] == "cute")
    total_links = sum(len(p["moves"]) for p in roster_out)
    print(f"SUCCESS! Wrote {out_path} ({os.path.getsize(out_path) / 1024:.1f} KB)")
    print(f"  Roster: {len(roster_out)} Pokemon (Legend={leg_cnt}, Ace={ace_cnt}, Cute={cute_cnt})")
    print(f"  Distinct Moves: {len(move_dict_out)}, Total Pokemon-Move pairs: {total_links}")

if __name__ == "__main__":
    main()

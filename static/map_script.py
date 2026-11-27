import json
import copy

# ---- Загрузка ----
with open("map_2.json", "r", encoding="utf-8") as f:
    m = json.load(f)

OLD_W, OLD_H = 40, 40
NEW_W, NEW_H = 60, 60

# ---- GID (чистые, без флагов) ----
FLOOR = 12
WALL_TOP = 18          # верхняя/нижняя стена
WALL_LEFT = 536870925  # diag flip Wall for connection
WALL_RIGHT = 2684354573 # h+diag flip Wall for connection
CORNER_TL = 3221225485  # h+v flip Wall for connection
CORNER_TR = 3758096397  # h+v+diag flip Wall for connection
CORNER_BL = 1073741837  # v flip Wall for connection
CORNER_BR = 2684354573  # h+diag flip Wall for connection

def idx(r, c):
    return r * NEW_W + c

# ---- Новый слой walls ----
walls = [0] * (NEW_W * NEW_H)

# 1) Перенос старых данных (40x40 -> 60x60, без сдвига)
old_walls = m["layers"][1]["data"]
for r in range(OLD_H):
    for c in range(OLD_W):
        walls[idx(r, c)] = old_walls[r * OLD_W + c]

# ---- Функции рисования ----
def draw_room(r0, c0, r1, c1):
    """Комната: пол внутри, стены по периметру."""
    for r in range(r0, r1 + 1):
        for c in range(c0, c1 + 1):
            walls[idx(r, c)] = FLOOR
    # верх/низ
    for c in range(c0, c1 + 1):
        walls[idx(r0 - 1, c)] = WALL_TOP
        walls[idx(r1 + 1, c)] = WALL_TOP
    # лево/право
    for r in range(r0, r1 + 1):
        walls[idx(r, c0 - 1)] = WALL_LEFT
        walls[idx(r, c1 + 1)] = WALL_RIGHT
    # углы
    walls[idx(r0 - 1, c0 - 1)] = CORNER_TL
    walls[idx(r0 - 1, c1 + 1)] = CORNER_TR
    walls[idx(r1 + 1, c0 - 1)] = CORNER_BL
    walls[idx(r1 + 1, c1 + 1)] = CORNER_BR

def draw_corr_h(r0, r1, c0, c1):
    """Горизонтальный коридор: пол в строках r0..r1, стены сверху/снизу."""
    for r in range(r0, r1 + 1):
        for c in range(c0, c1 + 1):
            walls[idx(r, c)] = FLOOR
    for c in range(c0, c1 + 1):
        walls[idx(r0 - 1, c)] = WALL_TOP
        walls[idx(r1 + 1, c)] = WALL_TOP

def draw_corr_v(r0, r1, c0, c1):
    """Вертикальный коридор: пол в столбцах c0..c1, стены слева/справа."""
    for r in range(r0, r1 + 1):
        for c in range(c0, c1 + 1):
            walls[idx(r, c)] = FLOOR
    for r in range(r0, r1 + 1):
        walls[idx(r, c0 - 1)] = WALL_LEFT
        walls[idx(r, c1 + 1)] = WALL_RIGHT

# ---- Новые комнаты ----
draw_room(2, 2, 10, 12)     # A
draw_room(2, 44, 10, 56)    # B
draw_room(46, 2, 56, 14)    # C
draw_room(46, 44, 56, 56)   # D
draw_room(44, 24, 52, 36)   # E

# ---- Коридоры ----
draw_corr_h(5, 7, 12, 13)    # A -> старая верхняя
draw_corr_h(5, 7, 31, 44)    # B -> старая правая
draw_corr_v(33, 46, 8, 10)   # C -> старая нижняя
draw_corr_v(30, 46, 48, 50)  # D -> старая правая
draw_corr_v(33, 44, 29, 31)  # E -> старая нижняя
draw_corr_v(10, 46, 6, 8)    # A -> C (левая магистраль)
draw_corr_v(10, 46, 50, 52)  # B -> D (правая магистраль)
draw_corr_h(50, 52, 14, 44)  # C -> D (нижняя магистраль)
draw_corr_h(4, 6, 12, 44)    # A -> B (верхняя магистраль)
draw_corr_h(48, 50, 36, 44)  # E -> D

# ---- Обновление карты ----
m["width"] = NEW_W
m["height"] = NEW_H
for layer in m["layers"]:
    layer["width"] = NEW_W
    layer["height"] = NEW_H

# Слой floor тоже расширяем
floor = m["layers"][0]
old_floor = floor["data"]
new_floor = [0] * (NEW_W * NEW_H)
for r in range(OLD_H):
    for c in range(OLD_W):
        new_floor[idx(r, c)] = old_floor[r * OLD_W + c]
floor["data"] = new_floor

# Слой walls — новый
m["layers"][1]["data"] = walls

# ---- Сохранение ----
with open("map_2_expanded.json", "w", encoding="utf-8") as f:
    json.dump(m, f, ensure_ascii=False, indent=1)

print("Готово: map_2_expanded.json (60x60)")
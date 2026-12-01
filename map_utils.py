"""Одна геометрия у сервера и навигации: прямоугольники и треугольные тайлы."""

import copy
import json
import math
import random
from collections import deque
from pathlib import Path

MAP_PATH = Path(__file__).parent / "static/map_2.json"
PLAYER_HITBOX_WIDTH, PLAYER_HITBOX_HEIGHT = 36, 12


def actors_overlap(x, y, ox, oy):
    return abs(x - ox) < PLAYER_HITBOX_WIDTH and abs(y - oy) < PLAYER_HITBOX_HEIGHT


def polygon_overlap(a, b):
    # SAT: касание границ разрешено, пересечение площадей запрещено.
    for poly in (a, b):
        for p, q in zip(poly, poly[1:] + poly[:1]):
            nx, ny = -(q[1] - p[1]), q[0] - p[0]
            av = [x * nx + y * ny for x, y in a]
            bv = [x * nx + y * ny for x, y in b]
            if max(av) <= min(bv) + 1e-7 or max(bv) <= min(av) + 1e-7:
                return False
    return True


class World:
    def __init__(self, path=MAP_PATH):
        self.map = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if "objects" in self.map:
            self.expand_objects()
        self.cols, self.rows, self.tile = (
            self.map["width"],
            self.map["height"],
            self.map["tilewidth"],
        )
        self.width, self.height = self.cols * self.tile, self.rows * self.tile
        self.walls = next(l["data"] for l in self.map["layers"] if l["name"] == "walls")
        self._spawn_cell = tuple(self.map.get("spawn_cell", [19, 60]))
        self.polygons = {}
        for r in range(self.rows):
            for c in range(self.cols):
                raw = self.walls[r * self.cols + c]
                gid = raw & 0x1FFFFFFF
                if not gid:
                    continue
                points = {2: [(0, 0), (1, 1), (0, 1)], 3: [(1, 0), (1, 1), (0, 1)]}.get(
                    gid, [(0, 0), (1, 0), (1, 1), (0, 1)]
                )
                result = []
                for x, y in points:
                    if raw & 0x20000000:
                        x, y = y, x
                    if raw & 0x80000000:
                        x = 1 - x
                    if raw & 0x40000000:
                        y = 1 - y
                    result.append(((c + x) * self.tile, (r + y) * self.tile))
                self.polygons[c, r] = result
        self.prop_cells = {}
        for obj in self.map.get("props", []):
            if not obj.get("solid", True):
                continue
            x, y = obj["x"], obj["y"]
            w, h = obj.get("hitbox", [32, 16])
            poly = [(x-w/2,y-h/2),(x+w/2,y-h/2),(x+w/2,y+h/2),(x-w/2,y+h/2)]
            for r in range(int((y-h/2)//self.tile),int((y+h/2)//self.tile)+1):
                for c in range(int((x-w/2)//self.tile),int((x+w/2)//self.tile)+1):
                    self.prop_cells.setdefault((c,r), []).append(poly)
        self._reachable = self._reachable_cells(self._spawn_cell)
        if not self.map.get("waypoints"):
            self.map["waypoints"] = [
                list(c)
                for c in sorted(self._reachable)
                if c[0] % 12 == 7 and c[1] % 12 == 7
            ]

        self._card_accessible=self.fork()._reachable_cells(self._spawn_cell)

    def fork(self):
        result=copy.copy(self)
        result._solid_cache={}
        result._nav_edges={}
        result.set_open_doors(set())
        return result

    def set_open_doors(self, opened):
        self.opened_doors=set(opened)
        self.door_cells={}
        for door in self.map.get("doors",[]):
            if not door.get("lock") or door["lock"] in self.opened_doors: continue
            x,y,w,h=door["x"],door["y"],door["w"],door["h"]
            poly=[(x,y),(x+w,y),(x+w,y+h),(x,y+h)]
            for r in range(y//32,(y+h-1)//32+1):
                for c in range(x//32,(x+w-1)//32+1):
                    self.door_cells.setdefault((c,r),[]).append(poly)
        self._solid_cache={}
        self._nav_edges={}

    def indoor(self,x,y):
        c,r=int(x//32),int(y//32)
        if not (0<=c<self.cols and 0<=r<self.rows): return False
        return self.map["layers"][1]["data"][r*self.cols+c]==2

    def center(self, cell):
        return ((cell[0] + 0.5) * self.tile, (cell[1] + 0.5) * self.tile)

    def solid(self, c, r):
        if not hasattr(self, "_solid_cache"):
            self._solid_cache = {}
        key=(c,r)
        if key not in self._solid_cache:
            self._solid_cache[key]=self.blocked(*self.center(key))
        return self._solid_cache[key]

    def blocked(
        self, x, y, half_w=PLAYER_HITBOX_WIDTH / 2, half_h=PLAYER_HITBOX_HEIGHT / 2
    ):
        if not math.isfinite(x) or not math.isfinite(y):
            return True
        left, right, top, bottom = x - half_w, x + half_w, y - half_h, y + half_h
        if left < 0 or top < 0 or right > self.width or bottom > self.height:
            return True
        rect = [(left, top), (right, top), (right, bottom), (left, bottom)]
        for r in range(int(top // self.tile), int((bottom - 1e-7) // self.tile) + 1):
            for c in range(
                int(left // self.tile), int((right - 1e-7) // self.tile) + 1
            ):
                poly = self.polygons.get((c, r))
                if poly and polygon_overlap(rect, poly):
                    return True
                if any(polygon_overlap(rect, prop) for prop in self.prop_cells.get((c,r), []) + getattr(self,"door_cells",{}).get((c,r), [])):
                    return True
        return False

    def line_clear(self, x, y, tx, ty, walls_only=False):
        # Traverse grid cells, then intersect the segment with nearby convex
        # polygons. This replaces hundreds of tiny hitbox checks per sight ray.
        if not (0 <= x < self.width and 0 <= tx < self.width and
                0 <= y < self.height and 0 <= ty < self.height):
            return False
        dx, dy = tx-x, ty-y
        c,r=int(x//self.tile),int(y//self.tile)
        end=(int(tx//self.tile),int(ty//self.tile))
        sx,sy=(1 if dx>=0 else -1),(1 if dy>=0 else -1)
        step_x=self.tile/abs(dx) if dx else math.inf
        step_y=self.tile/abs(dy) if dy else math.inf
        next_x=((c+(sx>0))*self.tile-x)/dx if dx else math.inf
        next_y=((r+(sy>0))*self.tile-y)/dy if dy else math.inf
        cells=[]
        while True:
            cells.append((c,r))
            if min(next_x,next_y)>1+1e-9: break
            if abs(next_x-next_y)<1e-9:
                cells.extend(((c+sx,r),(c,r+sy)))
                c+=sx;r+=sy;next_x+=step_x;next_y+=step_y
            elif next_x<next_y: c+=sx;next_x+=step_x
            else: r+=sy;next_y+=step_y
        # Include cells touching either endpoint, including exact tile corners.
        for px,py in ((x,y),(tx,ty)):
            ec,er=int(px//self.tile),int(py//self.tile)
            cells.extend((ec+dc,er+dr) for dc in (-1,0,1) for dr in (-1,0,1))
        checked=set()
        for c,r in set(cells):
            polygons=[] if walls_only else list(self.prop_cells.get((c,r),()))
            if (c,r) in self.polygons: polygons.append(self.polygons[c,r])
            polygons.extend(getattr(self,"door_cells",{}).get((c,r),[]))
            for poly in polygons:
                if id(poly) in checked: continue
                checked.add(id(poly))
                area=sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(poly,poly[1:]+poly[:1]))
                sign=1 if area>=0 else -1
                lo,hi=0.,1.
                for a,b in zip(poly,poly[1:]+poly[:1]):
                    ex,ey=b[0]-a[0],b[1]-a[1]
                    start=sign*(ex*(y-a[1])-ey*(x-a[0]))
                    change=sign*(ex*dy-ey*dx)
                    if abs(change)<1e-9:
                        if start<0: lo=2.;break
                    elif change>0: lo=max(lo,-start/change)
                    else: hi=min(hi,-start/change)
                    if lo>hi: break
                if lo<=hi: return False
        return True

    def _reachable_cells(self, start):
        seen = {start}
        queue = deque([start])
        while queue:
            c, r = queue.popleft()
            for cell in ((c + 1, r), (c - 1, r), (c, r + 1), (c, r - 1)):
                if cell not in seen and not self.blocked(*self.center(cell)):
                    x, y = self.center((c, r))
                    tx, ty = self.center(cell)
                    if self.blocked((x + tx) / 2, (y + ty) / 2):
                        continue
                    seen.add(cell)
                    queue.append(cell)
        return seen

    def expand_objects(self):
        # Compact authored rectangles -> tile layers shared by client and server.
        m = self.map
        tile = m.get("tilewidth", 32)
        cols, rows = m["size"][0] // tile, m["size"][1] // tile
        walls, ground = [0] * (cols * rows), [0] * (cols * rows)
        props = []
        for obj in m["objects"]:
            kind = obj["type"]
            if kind == "prop":
                props.append({k:v for k,v in obj.items() if k != "type"})
                continue
            if kind == "path":
                points = obj["points"]
                rng = random.Random(obj.get("seed", 0))
                radius = obj.get("width", 144) / 2
                for r in range(rows):
                    for c in range(cols):
                        px, py = (c+.5)*tile, (r+.5)*tile
                        for (ax,ay),(bx,by) in zip(points,points[1:]):
                            dx,dy=bx-ax,by-ay
                            t=max(0,min(1,((px-ax)*dx+(py-ay)*dy)/max(1,dx*dx+dy*dy)))
                            if math.hypot(px-ax-t*dx,py-ay-t*dy)<radius+rng.uniform(-18,18):
                                if ground[r*cols+c] != 2: ground[r*cols+c]=1
                                break
                continue
            x, y = obj["x"] // tile, obj["y"] // tile
            w, h = max(1, obj.get("w",tile)//tile), max(1,obj.get("h",tile)//tile)
            for r in range(max(0,y),min(rows,y+h)):
                for c in range(max(0,x),min(cols,x+w)):
                    if kind == "ground":
                        if obj["texture"]!="path" or ground[r*cols+c]!=2:
                            ground[r*cols+c] = {"grass":0,"path":1,"floor":2}[obj["texture"]]
                    elif kind in ("wall", "door", "triangle"):
                        walls[r*cols+c] = 0 if kind == "door" else obj.get("tile",1)
                    elif kind == "building":
                        ground[r*cols+c] = 2
                        walls[r*cols+c] = int(c in (x,x+w-1) or r in (y,y+h-1))
        m.update(width=cols,height=rows,tilewidth=tile,tileheight=tile,props=props,
                 doors=[o for o in m["objects"] if o["type"]=="door"],
                 layers=[{"name":"walls","data":walls},{"name":"ground","data":ground}])

    def spawn_items(self):
        # Choose only reachable, unobstructed positions near authored props.
        rng = random.Random()
        spots = []
        for obj in self.map.get("props", []):
            if not obj.get("loot", False): continue
            x, y = obj["x"], obj["y"]
            for dx,dy in ((0,-32),(0,32),(-40,0),(40,0),(-32,-32),(32,32)):
                px,py=x+dx,y+dy
                if (int(px//self.tile),int(py//self.tile)) in self._reachable and not self.blocked(px,py):
                    spots.append((px,py))
        if not spots:
            spots=[self.center(c) for c in sorted(self._reachable)]
        rng.shuffle(spots)
        # Keep objects from overlapping; spread four keys across map quadrants.
        counts=self.map.get("loot", {"key":4,"knife":12,"medkit":16,"food":26,"armor":8})
        items=[]
        for kind, count in counts.items():
            if kind not in ("key","knife","medkit","bandage","food","water","armor"): continue
            for n in range(count):
                candidates = spots
                if kind == "key":
                    candidates = [point for point in spots if (point[0]>=self.width/2)==bool(n%2) and (point[1]>=self.height/2)==bool(n//2)] or spots
                chosen = next((point for point in candidates if all(math.dist(point,(i["x"],i["y"]))>=24 for i in items)), None)
                if chosen is None: raise ValueError("Not enough reachable loot positions")
                x,y=chosen
                item={"id":f"{kind}-{n}","kind":kind,"x":x,"y":y}
                if kind=="key": item["key"]=n+1
                cabinet = next((o for o in self.map.get("props", []) if o["sprite"]=="locker"
                                and math.dist((x,y),o.get("access",[o["x"],o["y"]])) < 40),None)
                if cabinet and kind != "key": item["container"] = cabinet["id"]
                items.append(item)
        # All access cards spawn in the area reachable with EVERY lock closed.
        # Thus no card can be trapped behind its own door or a dependency cycle.
        accessible=self._card_accessible
        card_spots=[point for point in spots if (int(point[0]//32),int(point[1]//32)) in accessible]
        for lock in sorted({d["lock"] for d in self.map.get("doors",[]) if d.get("lock")}):
            point=next((q for q in card_spots if all(math.dist(q,(i["x"],i["y"]))>=24 for i in items)),None)
            if point is None: raise ValueError("No accessible keycard spawn")
            items.append({"id":"card-"+lock,"kind":"keycard","door":lock,"x":point[0],"y":point[1]})
        return items

    def spawn(self, actors=()):
        actors = list(actors)
        ac, ar = self._spawn_cell
        for cell in sorted(
            self._reachable, key=lambda c: ((c[0] - ac) ** 2 + (c[1] - ar) ** 2, c)
        ):
            x, y = self.center(cell)
            if all(not actors_overlap(x, y, p.x, p.y) for p in actors):
                return x, y
        raise ValueError("Нет свободного места")

    def public(self):
        return {
            "width": self.width,
            "height": self.height,
            "tile_size": self.tile,
            "cols": self.cols,
            "rows": self.rows,
            "walls": self.walls,
            "polygons": [v for v in self.polygons.values()],
            "map": {k:v for k,v in self.map.items() if k not in ("objects", "items")},
        }

"""iPad mini 6 각도 조절 거치대. 받침 + 등받이 판, 등받이를 꽂는 홈으로 각도가 바뀜.
좌표: X 좌우, Y 앞(-)에서 뒤(+), Z 위. 단위 mm."""
from math import radians, sin, cos, tan
from build123d import *
import sys, os
IPAD_W, IPAD_H, IPAD_T = 195.4, 134.8, 6.3      # Apple 공식 치수
ANGLES = [30, 38, 47, 57, 66]                    # 책상에서 잰 화면 각도
W = 150                                          # 받침 폭
RAIL = 16                                        # 옆 레일 폭
FLOOR = 4; SEAT = 7                              # 바닥 두께, 아이패드가 앉는 높이
LIP_T = 5; LIP_H = 8                             # 앞턱 두께, 앉는 면 위로 높이
RAIL_H = 18; SLOT_D = 13                         # 레일 높이, 홈 깊이
PT = 5; CLR = 0.3                                # 등받이 두께, 홈 여유
REST_H = 62                                      # 앉는 면에서 등받이 윗면까지
LEG = SLOT_D - 0.5
# 앞턱 안쪽 면 = Y 0. 아이패드 뒤쪽 아래 모서리의 Y
def corner_y(a): return IPAD_T * sin(radians(a)) + 0.2
R = PT / 2                                       # 등받이 윗면은 반원
def plate_y(a):
    """등받이 중심의 Y: 반원 윗면이 아이패드 뒷면에 닿는 위치."""
    t = radians(a); zc = REST_H - R              # 반원 중심 높이 (앉는 면 기준)
    # 뒷면 직선: (y-yc)*sin t - z*cos t = 0, 중심까지 거리 R (뒤쪽)
    return corner_y(a) + (zc * cos(t) + R) / sin(t)
ys = [plate_y(a) for a in ANGLES]
BACK = max(ys) + 14
def box(x0, x1, y0, y1, z0, z1): return Pos((x0+x1)/2, (y0+y1)/2, (z0+z1)/2) * Box(x1-x0, y1-y0, z1-z0)
h = W/2
base = box(-h, h, -LIP_T, 20, 0, SEAT)                       # 앞 자리
base += box(-h, h, -LIP_T, 0, 0, SEAT + LIP_H)               # 앞턱
for s in (-1, 1):
    base += box(min(s*h, s*(h-RAIL)), max(s*h, s*(h-RAIL)), 12, BACK, 0, RAIL_H)
base += box(-h, h, BACK-14, BACK, 0, FLOOR)                  # 뒤 가로대
base += box(-8, 8, 12, BACK-4, 0, FLOOR)                     # 가운데 보강
# 아이패드 아래쪽이 레일 앞부분에 안 걸리게 레일 앞을 비스듬히 깎음 (가장 누운 각도 기준보다 조금 더)
a0 = radians(ANGLES[0]); y0 = corner_y(ANGLES[0])
cut = Plane.YZ * make_face(Polyline((-1, SEAT), (y0-0.0, SEAT), (y0 + 60, SEAT + 60*tan(a0) - 1.0*0), (y0+60, 90), (-1, 90), close=True))
rails_only = extrude(cut, W, both=True) & box(-h-1, h+1, 0.0, 60, SEAT, 90)
base -= rails_only
for y in ys:
    base -= box(-h-1, h+1, y - PT/2 - CLR/2, y + PT/2 + CLR/2, RAIL_H - SLOT_D, RAIL_H + 1) & (box(-h-1, -h+RAIL, 0, 300, 0, 99) + box(h-RAIL, h+1, 0, 300, 0, 99))
# 등받이: 눕혀서 출력. 다리 두 개가 레일 홈에 꽂힘
TOP = SEAT + REST_H                                           # 바닥에서 윗면까지
z_leg = RAIL_H - LEG - 0.0
pw = W - 2*RAIL - 1                                          # 레일 사이 몸통 폭
plate = box(-h, h, -PT/2, PT/2, z_leg, TOP - R)
plate -= box(-pw/2, pw/2, -9, 9, 0, FLOOR + 6)               # 가운데는 바닥 보강 위로 띄움
plate -= extrude(Plane.XZ.offset(9) * Pos(0, 40) * SlotOverall(84, 26), -18)   # 무게 줄이고 선 지나는 구멍
topw = 118                                                    # 윗면 폭: 카메라 자리(가장자리)를 피함
for s in (-1, 1):                                             # 위로 갈수록 좁게
    tri = Plane.XZ.offset(9) * make_face(Polyline((s*(h+1), RAIL_H+6), (s*h, RAIL_H+6), (s*topw/2, TOP-10), (s*topw/2, TOP+9), (s*(h+1), TOP+9), close=True))
    plate -= extrude(tri, -18)
plate += Pos(0, 0, TOP - R) * Rot(0, 90, 0) * Cylinder(R, topw)
base = base.solids().sort_by(SortBy.VOLUME)[-1] if len(base.solids()) > 1 else base
for sx in (-1, 1):                                            # 지름 10 고무발 자리 (깊이 1)
    for yy in (4.5, BACK-9):
        base -= Pos(sx*(h-9), yy, 0.5) * Cylinder(5.4, 1)
def soften(p, r, f):
    try: return chamfer(f(p), r)
    except Exception as e: print('chamfer skip', e); return p
base = soften(base, 1.2, lambda p: p.edges().filter_by(Axis.Z).filter_by(lambda e: abs(abs(e.center().X)-h) < .01 and (abs(e.center().Y+LIP_T) < .01 or abs(e.center().Y-BACK) < .01)))
base = soften(base, 1.0, lambda p: p.edges().filter_by(Axis.X).filter_by(lambda e: abs(e.center().Z-(SEAT+LIP_H)) < .01))
def ipad(a, t=IPAD_T):
    b = Pos(0, IPAD_H/2, t/2) * Box(IPAD_W, IPAD_H, t)        # 뒷면이 z=0, 아래 모서리가 원점
    return Pos(0, corner_y(a), SEAT) * Rot(a, 0, 0) * b
def plate_at(i): return Pos(0, ys[i], 0) * plate
if __name__ == '__main__':
    print('받침 크기', base.bounding_box().size, '부피 cm3', round(base.volume/1000, 1), 'solids', len(base.solids()), base.is_valid)
    print('등받이 크기', plate.bounding_box().size, '부피 cm3', round(plate.volume/1000, 1), 'solids', len(plate.solids()), plate.is_valid)
    print('홈 간격', [round(b-a, 1) for a, b in zip(sorted(ys), sorted(ys)[1:])])
    for i, a in enumerate(ANGLES):
        ip, pl = ipad(a), plate_at(i)
        v = lambda s: 0 if s is None else sum(x.volume for x in s.solids())
        t = radians(a); L = (REST_H - R + R*cos(t)) / sin(t)   # 닿는 점까지 경사 길이 근사
        g = (IPAD_H/2)*cos(t) - (IPAD_T/2)*sin(t) + corner_y(a)
        lipview = (LIP_H - IPAD_T*cos(t)) / sin(t)
        m_i, m_s = 0.293*9.81, (base.volume + plate.volume)/1e6*1.25*0.45*9.81   # 채움 적은 출력물은 대략 45%
        s_top = 125.0; hz, hy = SEAT + s_top*sin(t), corner_y(a) + s_top*cos(t)
        arm = hz*sin(t) - (BACK - hy)*cos(t)                   # 화면 위쪽을 화면 직각으로 누를 때 뒤로 넘어가는 힘
        tip = (m_i*(BACK-g) + m_s*(BACK-55))/arm if arm > 0 else 99
        print('   위쪽을 눌러 넘어가는 힘 %.1f N' % tip)
        print(a, '도: 겹침 받침 %.3f 등받이 %.3f 받침-등받이 %.3f' % (v(ip & base), v(ip & pl), v(base & pl)), '| 받치는 위치 %.0f/%.1f' % (L, IPAD_H), '| 무게중심 Y %.0f (받침 %.0f~%.0f)' % (g, -LIP_T, BACK), '| 턱이 가리는 폭 %.1f' % lipview, '| 등받이까지 틈 %.3f' % ip.distance_to(pl))

    out = sys.argv[1] if len(sys.argv) > 1 else None
    if out:
        os.makedirs(out, exist_ok=True)
        flat = Rot(-90, 0, 0) * plate; bb = flat.bounding_box(); flat = Pos(0, -bb.min.Y - LIP_T - 0 + 0, -bb.min.Z) * flat
        flat = Pos(0, -(flat.bounding_box().max.Y) - LIP_T - 6, 0) * flat
        base.label, flat.label = 'base', 'back_plate'
        export_stl(base, out + '/stand_base.stl'); export_stl(Pos(0,0,0)*flat, out + '/stand_back_plate.stl')
        export_step(Compound(children=[base, flat]), out + '/stand.step')
        m = Mesher(); m.add_shape(base, part_number='base'); m.add_shape(flat, part_number='back_plate'); m.write(out + '/stand_ipad_mini6.3mf')
        print('출력판 배치', (base + flat).bounding_box().size)
        for i in (0, 2, 4):
            ex = ExportSVG(scale=2.2, margin=6)
            ex.add_layer('b', line_color=(30,45,55), line_weight=.5); ex.add_layer('p', line_color=(200,95,50), line_weight=.5); ex.add_layer('i', line_color=(60,130,200), line_weight=.5)
            view = lambda s: s.project_to_viewport((-420, -520, 330), look_at=(0, 60, 45))[0]
            allp = [base, plate_at(i), ipad(ANGLES[i])]
            whole = Compound(children=allp)
            for layer, s in zip('bpi', allp): ex.add_shape(view(s), layer=layer)
            ex.write('stand_%d.svg' % ANGLES[i])

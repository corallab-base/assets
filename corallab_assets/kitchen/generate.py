"""Generate kitchen.urdf, its meshes and collision_boxes.json from kitchen_measurements.yaml.

python corallab_assets/kitchen/generate.py

Needs numpy and PyYAML. The base shape in source/ is resized to the measurements;
closed doors and drawer are the zero pose.
"""
import argparse
import json
from pathlib import Path
import re
import shutil
import xml.etree.ElementTree as ET
import numpy as np
import yaml

HERE=Path(__file__).resolve().parent
ROOM=('Floor','Rear wall','Right wall')
# link: (object-name prefix, (hinge side, angle in degrees) at which source/ models it open, or None if closed)
DOORS={
    'lower_left_door':('Lower left closed door',None),
    'lower_right_door':('Lower right closed door',None),
    'sink_left_door':('Sink base left closed door',None),
    'sink_right_door':('Sink base right closed door',None),
    'upper_right_unit_left_door':('Upper left open door',('left',102)),
    'upper_right_unit_right_door':('Upper right open door',('right',90)),
    'center_upper_left_door':('Center upper left door',None),
    'center_upper_right_door':('Center upper right door',None),
    'left_upper_left_door':('Left upper left door',None),
    'left_upper_right_door':('Left upper right door',None),
}
DRAWER=('Closed drawer box','Closed lower right drawer front','Drawer handle')


def slug(name):return re.sub(r'[^a-z0-9]+','_',name.lower()).strip('_')
def fmt(v):return ' '.join(f'{x+0.:.6g}' for x in np.round(np.atleast_1d(v),6))
def srgb(c):
    c=np.asarray(c,float);return np.where(c<=.0031308,12.92*c,1.055*np.clip(c,0,None)**(1/2.4)-.055)


def rotate_z(points,pivot,angle):
    c,s=np.cos(angle),np.sin(angle);p=points.copy()
    p[:,:2]=(points[:,:2]-pivot)@np.array([[c,-s],[s,c]]).T+pivot
    return p


def bounds_box(name,points):
    lo,hi=points.min(0),points.max(0)
    return dict(name=name,center=((lo+hi)/2).tolist(),size=(hi-lo).tolist())


def hinge_sign(side):
    """Rotation direction about +z that opens the door (x points left)."""
    if side not in ('left','right'):raise ValueError(f'hinge must be left or right, got {side!r}')
    return -1 if side=='left' else 1


def leaf_pivot(leaf,angle,side):
    """Hinge of a door at the given opening: middle of the leaf's hinge-side edge."""
    sign=hinge_sign(side);a=np.radians(angle)*sign
    along=np.array([np.cos(a),np.sin(a)])*sign  # hinge -> free edge
    normal=np.array([-along[1],along[0]]);xy=leaf[:,:2];u,v=xy@along,xy@normal
    return along*u.min()+normal*(v.min()+v.max())/2


def door_parts(parts,prefix):
    own=[p for p in parts if p['name'].startswith(prefix)]
    return own,next(p['v'] for p in own if p['name'].endswith('leaf'))


def load_source(folder):
    """Base kitchen shape with every door closed, so that resizing does not skew open doors."""
    meta=json.loads((folder/'kitchen_geometry.json').read_text())
    with np.load(folder/'kitchen_geometry.npz') as a:
        parts=[dict(name=o['name'],color=srgb(o['color_linear']),v=a[o['key']+'_vertices'],f=a[o['key']+'_faces']) for o in meta['objects']]
    for prefix,opened in DOORS.values():
        if opened is None:continue
        side,angle=opened;own,leaf=door_parts(parts,prefix);pivot=leaf_pivot(leaf,angle,side)
        for p in own:p['v']=rotate_z(p['v'],pivot,-hinge_sign(side)*np.radians(angle))
    return parts,json.loads((folder/'collision_template.json').read_text())


def read_config(path):
    """Load and check the measurements; return config with lengths in metres plus derived heights."""
    cfg=yaml.safe_load(path.read_text());m=cfg['measured'];c=cfg['assumed']
    for k,v in m.items():
        if not np.isfinite(v) or v<=0:raise ValueError('Measurement must be positive: '+k)
    for k,v in c.items():
        if not np.isfinite(v) or (v<0 and k!='countertop_wall_side_x'):raise ValueError('Invalid value: '+k)
    if set(cfg['doors'])!=set(DOORS):raise ValueError(f'doors must list exactly: {", ".join(DOORS)}')
    for k,d in cfg['doors'].items():
        hinge_sign(d['hinge'])
        if not 0<d['max_open']<=180:raise ValueError(f'{k}: max_open must be in (0, 180]')
    if cfg['drawer']['travel']<=0 or cfg['drawer']['mass']<=0 or cfg['drawer']['clearance']<0 or cfg['door_density']<=0:raise ValueError('Invalid drawer or door_density value')
    m={k:v/100 for k,v in m.items()};c={k:v/100 for k,v in c.items()}
    door_bottom=m['countertop_height']+m['countertop_to_tall_upper_right_door_bottom'];door_top=door_bottom+m['tall_upper_door_height']
    bottom=door_bottom-c['upper_door_bottom_recess'];top=bottom+m['tall_upper_cabinet_height']
    if abs(top-door_top-c['upper_door_top_recess'])>1e-6:raise ValueError('tall_upper_cabinet_height must equal tall_upper_door_height plus the top and bottom recesses')
    ceiling=top-c['ceiling_board_thickness'];board=c['shelf_board_thickness']
    upper=ceiling-m['top_compartment_clear_height'];middle=upper-board-m['middle_compartment_clear_height'];floor=middle-board-m['lowest_compartment_clear_height']
    if floor-board<bottom-1e-9:raise ValueError('The shelves do not fit inside tall_upper_cabinet_height')
    if m['lowest_shelf_usable_depth']+c['upper_back_panel_thickness']>m['upper_cabinet_outer_depth']+1e-9:raise ValueError('Shelf depth and back panel do not fit upper_cabinet_outer_depth')
    if m['tall_upper_cabinet_width']>.65:raise ValueError('tall_upper_cabinet_width above 65 cm runs into the right wall')
    z=dict(door_bottom=door_bottom,door_top=door_top,short_door_bottom=door_top-m['central_short_door_height'],bottom=bottom,top=top,ceiling=ceiling,floor=floor,middle=middle,upper=upper)
    return cfg,m,c,z


def remap(v,old_lo,old_hi,new_lo,new_hi):return new_lo+(v-old_lo)*(new_hi-new_lo)/(old_hi-old_lo)


def resize(parts,boxes,m,c,z):
    """Move every part and fixed collision box from the base shape to the measured dimensions.

    The numeric literals are the dimensions of the base shape in source/.
    """
    lookup={p['name']:np.array([p['v'].min(0),p['v'].max(0)]) for p in parts}
    rim=np.array([lookup[k] for k in ('Sink left rim','Sink right rim','Sink rear rim','Sink front rim')])
    sx=m['sink_rim_width']/np.ptp(rim[:,:,0]);sy=m['sink_rim_front_back_depth']/np.ptp(rim[:,:,1])
    sink_x=lambda v:c['sink_center_x']+(v-.48)*sx
    sink_y=lambda v:c['sink_center_y']+(v-.315)*sy
    right=c['countertop_wall_side_x'];left=right+m['countertop_overall_width'];height=m['countertop_height'];depth=m['countertop_overall_depth']
    if sink_x(.82)>=left or sink_x(.14)<=right or sink_y(.09)<=0 or sink_y(.54)>=depth:raise ValueError('The sink does not fit inside the countertop')
    back=c['upper_back_wall_gap'];front=back+m['upper_cabinet_outer_depth'];inner_back=back+c['upper_back_panel_thickness'];shelf_front=inner_back+m['lowest_shelf_usable_depth']
    central=m['central_upper_cabinet_width'];units_left=central+m['left_upper_cabinet_width'];wall_left=lookup['Rear wall'][1,0]
    if max(left,units_left)>wall_left+1e-6:print(f'Note: the kitchen is wider than the rear wall, which ends at x = {wall_left:.2f} m')
    bowl_bottom=lookup['Sink bowl'][0,2]
    def transform(name,points,ref):
        p=np.array(points,float);lo,hi=ref
        if name.startswith(('Upper ','Center upper ','Left upper ')):
            center=name.startswith('Center upper ')
            if center:span=(0,.9,0,central)
            elif name.startswith('Left upper '):span=(.9,1.5,central,units_left)
            else:span=(-.6,0,-m['tall_upper_cabinet_width'],0)
            p[:,0]=remap(p[:,0],*span)
            if 'door' in name:
                p[:,1]+=front-.30;old=(1.685 if center else 1.385,2.105);new=(z['short_door_bottom'] if center else z['door_bottom'],z['door_top'])
                if 'handle' in name:p[:,2]+=(sum(new)-sum(old))/2
                else:p[:,2]=remap(p[:,2],*old,*new)
                return p
            if 'back' in name:p[:,1]=remap(p[:,1],lo[1],hi[1],back,inner_back)
            elif any(w in name for w in ('floor','shelf','ceiling')):p[:,1]=remap(p[:,1],lo[1],hi[1],inner_back,shelf_front)
            elif 'frame' in name:p[:,1]=remap(p[:,1],.28,.30,front-.02,front)
            elif 'side' in name:p[:,1]=remap(p[:,1],.04,.30,inner_back,front)
            else:p[:,1]=remap(p[:,1],.02,.30,back,front)
            top=z['top'];bottom=z['short_door_bottom']-c['upper_door_bottom_recess'] if center else z['bottom'];board=c['shelf_board_thickness']
            if 'floor' in name:a,b=z['floor']-board,z['floor']
            elif 'shelf 1' in name:a,b=z['middle']-board,z['middle']
            elif 'shelf 2' in name:a,b=z['upper']-board,z['upper']
            elif 'ceiling' in name:a,b=z['ceiling'],top
            elif 'bottom frame' in name:a,b=bottom,z['floor']
            elif 'top frame' in name:a,b=top-.05,top
            elif 'vertical frame' in name:a,b=z['floor'],top-.05
            elif 'back' in name:a,b=bottom+.02,top-.02
            else:a,b=bottom,top
            p[:,2]=remap(p[:,2],lo[2],hi[2],a,b)
        elif name.startswith('Counter '):
            p[:,2]=remap(p[:,2],.87,.91,height-m['countertop_thickness'],height)
            if name=='Counter left':p[:,0]=remap(p[:,0],.82,1.52,sink_x(.82),left)
            elif name=='Counter right':p[:,0]=remap(p[:,0],-.63,.14,right,sink_x(.14))
            else:p[:,0]=sink_x(p[:,0])
            if name=='Counter behind sink':p[:,1]=remap(p[:,1],0,.09,0,sink_y(.09))
            elif name=='Counter in front of sink':p[:,1]=remap(p[:,1],.54,.63,sink_y(.54),depth)
            else:p[:,1]=remap(p[:,1],0,.63,0,depth)
        elif name.startswith('Sink ') and not name.startswith('Sink base '):
            p[:,0]=sink_x(p[:,0]);p[:,1]=sink_y(p[:,1])
            if name.startswith(('Sink bowl','Sink drain')):p[:,2]=height+(p[:,2]-.91)*m['modeled_bowl_depth']/(.91-bowl_bottom)
            else:p[:,2]+=height-.91
        elif name in ('Faucet base','Curved faucet'):p+=[c['sink_center_x']-.48,c['sink_center_y']-.315,height-.91]
        elif name=='Short marble backsplash':p[:,0]=remap(p[:,0],-.63,1.52,right,left);p[:,2]+=height-.91
        elif name.startswith(('Lower ','Closed ','Drawer ','Sink base ','Dishwasher ')):
            delta=depth-c['lower_counter_front_overhang']-.60
            if lo[1]>.45:p[:,1]+=delta
            elif hi[1]>.55:p[:,1]=remap(p[:,1],lo[1],hi[1],lo[1],hi[1]+delta)
            p[:,2]*=(height-m['countertop_thickness'])/.87
        return p
    parts=[dict(p,v=transform(p['name'],p['v'],lookup[p['name']])) for p in parts]
    out=[]
    for b in boxes:
        v=np.array([b['lo'],b['hi']]);v=transform(b['name'],v,lookup.get(b['name'],v));out.append(dict(name=b['name'],lo=v.min(0),hi=v.max(0)))
    return parts,out


def build(parts,boxes,cfg):
    """Return links as name -> dict(origin, parts, boxes, joint); geometry is link-local."""
    links={'kitchen':dict(origin=np.zeros(3),parts=[],boxes=[],joint=None),
           'room':dict(origin=np.zeros(3),parts=[],boxes=[],joint=dict(type='fixed'))}
    moving=set()
    for link,(prefix,_) in DOORS.items():
        door=cfg['doors'][link];own,leaf=door_parts(parts,prefix)
        mid=(leaf[:,0].min()+leaf[:,0].max())/2;handle=next(p['v'] for p in own if p['name'].endswith('handle'))
        if (handle[:,0].mean()>mid)==(door['hinge']=='left'):  # keep the handle opposite the hinge
            own=[dict(p,v=p['v']*[-1,1,1]+[2*mid,0,0],f=p['f'][:,::-1]) for p in own];leaf=next(p['v'] for p in own if p['name'].endswith('leaf'))
        origin=np.array([*leaf_pivot(leaf,0,door['hinge']),leaf[:,2].min()]);local=[dict(p,v=p['v']-origin) for p in own]
        links[link]=dict(origin=origin,parts=local,boxes=[bounds_box(p['name'],p['v']) for p in local],density=cfg['door_density'],
            joint=dict(type='revolute',axis=(0,0,hinge_sign(door['hinge'])),upper=np.radians(door['max_open']),effort=50,velocity=3,damping=.5,friction=.1))
        moving|={p['name'] for p in own}
    own=[p for p in parts if p['name'].startswith(DRAWER)];moving|={p['name'] for p in own}
    front=next(p['v'] for p in own if p['name']==DRAWER[1]);gap=cfg['drawer']['clearance']/100
    origin=np.array([(front[:,0].min()+front[:,0].max())/2,front[:,1].min(),front[:,2].min()]);shifted=[]
    for p in own:
        v=p['v']
        if p['name']==DRAWER[0]:
            # The base shape's box touches its housing and overlaps the front rail; trim it so it can slide.
            lo,hi=v.min(0),v.max(0);new_lo=np.array([lo[0]+gap,lo[1]+gap,front[:,2].min()]);new_hi=np.array([hi[0]-gap,front[:,1].min(),hi[2]-gap])
            v=new_lo+(v-lo)*(new_hi-new_lo)/(hi-lo)
        shifted.append(dict(p,v=v-origin))
    links['drawer']=dict(origin=origin,parts=shifted,boxes=[bounds_box(p['name'],p['v']) for p in shifted],mass=cfg['drawer']['mass'],
        joint=dict(type='prismatic',axis=(0,1,0),upper=cfg['drawer']['travel']/100,effort=100,velocity=1,damping=5,friction=1))
    for p in parts:
        if p['name'] not in moving:links['room' if p['name'] in ROOM else 'kitchen']['parts'].append(p)
    for b in boxes:
        if b['name'] not in moving and b['name'] not in ROOM:links['kitchen']['boxes'].append(bounds_box(b['name'],np.array([b['lo'],b['hi']])))
    for p in parts:
        if p['name'] in ROOM:links['room']['boxes'].append(bounds_box(p['name'],p['v']))
        if p['name']=='Dishwasher pull':links['kitchen']['boxes'].append(bounds_box(p['name'],p['v']))
    return links


def inertial(link):
    """Composite inertia of the collision boxes at uniform density."""
    size=np.array([b['size'] for b in link['boxes']]);center=np.array([b['center'] for b in link['boxes']])
    m=size.prod(1)*link.get('density',1.);m*=link.get('mass',m.sum())/m.sum();com=m@center/m.sum();I=np.zeros((3,3))
    for mi,s,c in zip(m,size,center-com):I+=mi*(np.diag((s@s-s*s)/12)+(c@c)*np.eye(3)-np.outer(c,c))
    return m.sum(),com,I


def write(links,out):
    mesh_dir=out/'meshes/visual'
    if mesh_dir.exists():shutil.rmtree(mesh_dir)
    mesh_dir.mkdir(parents=True);robot=ET.Element('robot',name='kitchen');materials={};used=set()
    for link in links.values():
        for p in link['parts']:
            key=fmt(p['color']);materials.setdefault(key,f'kitchen_{len(materials):02d}')
    # Ignored by other parsers; lets MuJoCo resolve the relative mesh paths and keep the visuals.
    ET.SubElement(ET.SubElement(robot,'mujoco'),'compiler',strippath='false',discardvisual='false')
    for rgb,name in materials.items():ET.SubElement(ET.SubElement(robot,'material',name=name),'color',rgba=rgb+' 1')
    for name,link in links.items():
        e=ET.SubElement(robot,'link',name=name)
        if link['joint'] and link['joint']['type']!='fixed':
            m,com,I=inertial(link);i=ET.SubElement(e,'inertial');ET.SubElement(i,'origin',xyz=fmt(com),rpy='0 0 0');ET.SubElement(i,'mass',value=f'{m:.6g}')
            ET.SubElement(i,'inertia',**{'i'+'xyz'[r]+'xyz'[c]:f'{I[r,c]:.6g}' for r in range(3) for c in range(r,3)})
        for p in link['parts']:
            file=slug(p['name'])+'.obj'
            if file in used:raise ValueError('Duplicate mesh name '+file)
            used.add(file)
            with (mesh_dir/file).open('w') as f:
                f.write(f'o {slug(p["name"])}\n');f.writelines('v %.6f %.6f %.6f\n'%tuple(v) for v in p['v']+0.);f.writelines('f %d %d %d\n'%tuple(t) for t in p['f']+1)
            v=ET.SubElement(e,'visual',name=slug(p['name']));ET.SubElement(ET.SubElement(v,'geometry'),'mesh',filename='meshes/visual/'+file)
            ET.SubElement(v,'material',name=materials[fmt(p['color'])])
        for b in link['boxes']:
            c=ET.SubElement(e,'collision');ET.SubElement(c,'origin',xyz=fmt(b['center']),rpy='0 0 0');ET.SubElement(ET.SubElement(c,'geometry'),'box',size=fmt(b['size']))
    for name,link in links.items():
        j=link['joint']
        if j is None:continue
        e=ET.SubElement(robot,'joint',name=name+'_joint',type=j['type']);ET.SubElement(e,'parent',link='kitchen');ET.SubElement(e,'child',link=name)
        ET.SubElement(e,'origin',xyz=fmt(link['origin']),rpy='0 0 0')
        if j['type']=='fixed':continue
        ET.SubElement(e,'axis',xyz=fmt(j['axis']));ET.SubElement(e,'limit',lower='0',upper=f'{j["upper"]:.6g}',effort=str(j['effort']),velocity=str(j['velocity']))
        ET.SubElement(e,'dynamics',damping=str(j['damping']),friction=str(j['friction']))
    ET.indent(robot);ET.ElementTree(robot).write(out/'kitchen.urdf',encoding='utf-8',xml_declaration=True)
    boxes={n:dict(origin=np.round(l['origin'],6).tolist(),boxes=[dict(name=b['name'],center=np.round(b['center'],6).tolist(),size=np.round(b['size'],6).tolist()) for b in l['boxes']]) for n,l in links.items()}
    (out/'collision_boxes.json').write_text(json.dumps(dict(units='metres',frame='link-local; origin is the link position in the kitchen frame with everything closed',links=boxes),indent=1)+'\n')


def main():
    p=argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('--measurements',type=Path,default=HERE/'kitchen_measurements.yaml')
    p.add_argument('--out',type=Path,default=HERE,help='folder to write to (default: this one)');a=p.parse_args()
    cfg,m,c,z=read_config(a.measurements);parts,boxes=load_source(HERE/'source')
    links=build(*resize(parts,boxes,m,c,z),cfg);write(links,a.out)
    print(f'{a.out}: {len(links)} links, {sum(len(l["parts"]) for l in links.values())} meshes, {sum(len(l["boxes"]) for l in links.values())} collision boxes')


if __name__=='__main__':main()

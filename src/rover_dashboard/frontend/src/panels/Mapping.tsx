import { useEffect, useRef } from 'react';
import { C } from '../colours';
import { fixed, KIND } from '../format';
import { mapTurn } from '../geometry';
import { ask, useHello, useLive, usePageStreams, useStream } from '../hooks';
import { useStored } from '../link/store';
import type { CloudDescription, Costmap, Diagnostics, GridDescription, MapCloudDescription, Mapping as MappingDocument, Objects, Obstacles, PictureDescription, Poses, Status } from '../link/types';
import { partText } from '../mapping';
import { costmapColour, mapColour, useGridPicture, useTerrainPicture, wallColour } from '../terrain';
import { Choice, Panel, Readout, Toggle } from '../widgets/basics';
import { CloudView } from '../widgets/CloudView';
import { Picture } from '../widgets/Picture';
import { TopDown } from '../widgets/TopDown';

// MAPPING: what the rover knows of the ground around it, from its depth camera alone (the lidar was taken
// off). RTAB-Map makes the odometry, the map (an occupancy grid for navigation) and the 3D map from the
// D455; Nav2's costmap nodes make the local and the global costmap; rover_depth_camera marks steps, ground
// too steep or too rough, and drops as obstacles. The map shows them in layers on a metre grid, moved with
// the mouse and zoomed with the wheel; the 3D map turns with the mouse. A part that does not run is said to
// be missing, with how to start it; nothing is drawn in its place.

type Shown = Record<string, boolean>;
const LAYERS: [string, string, string][] = [
  ['map', 'MAP (RTAB-MAP)', C.bright],
  ['global', 'GLOBAL COSTMAP', C.warn],
  ['local', 'LOCAL COSTMAP', C.bad],
  ['terrain', 'TERRAIN GRID', C.dim],
  ['obstacles', 'OBSTACLES (DEPTH)', C.depth],
  ['noGo', 'NO-GO CELLS', C.noGo],
  ['path', 'PATH', C.path],
  ['objects', 'MISSION OBJECTS', C.object],
  ['markers', 'DELIVERY MARKERS', C.object],
];
const FIRST_LAYERS: Shown = { map: true, global: true, local: true, terrain: false, obstacles: true, noGo: true, path: true, objects: true, markers: true };
const VIEWS = ['MAP', '3D MAP', 'DEPTH', 'CLOUD', 'DETECTIONS'] as const;
type View = (typeof VIEWS)[number];
const RANGES = [3, 6, 10, 20, 50, 100];
const UPS = ['ROVER UP', 'MAP UP'] as const;
type Up = (typeof UPS)[number];
// the large streams of this page: switched off when the page is left (unless the next page wants them)
const HEAVY = ['map_grid', 'global_costmap', 'map_cloud', 'depth'];
// the stream a view needs of its own: switched off again when the view is left
const OWN_STREAM: Partial<Record<View, string>> = { '3D MAP': 'map_cloud', DEPTH: 'depth' };
const MAP_AGE_MS = 30000; // the maps come every few seconds: one is shown this long
const DETAILS = ['HALF', 'FULL'] as const; // the depth picture from every 2 x 2 pixels, or from every pixel

/** What stands over the map while there is none: what is missing and how it is started. */
function NoMap({ odometryTopic, mapTopic }: { odometryTopic: string; mapTopic: string }) {
  return (
    <div className="stage-empty">
      <div className="stage-empty-title">NO MAP YET · RTAB-MAP IS NOT RUNNING</div>
      <div>
        The map is made by RTAB-Map from the D455 depth camera (its colour picture and its depth): the odometry, an occupancy grid and a 3D map. Nothing of it arrives: no odometry on {odometryTopic}, no map on {mapTopic}.
      </div>
      <div className="stage-empty-how">
        <div>
          <b>Camera on a table</b> (the camera stands in for the rover; the map is thrown away at the next start):
        </div>
        <code>source ~/rover_ws/install/setup.bash &amp;&amp; ros2 launch rover_bringup bench.launch.py</code>
        <div>
          <b>On the rover</b> (needs the measured camera mounting in sensor_mounts.yaml; the map is kept):
        </div>
        <code>source ~/rover_ws/install/setup.bash &amp;&amp; ros2 launch rover_bringup mapping.launch.py</code>
      </div>
      <div className="note">The dashboard alone starts no camera and no mapping. The terrain grid, its obstacles and the local costmap need no map and are drawn as soon as they arrive.</div>
    </div>
  );
}

export function Mapping({ status, now }: { status?: Status; now: number }) {
  const hello = useHello();
  const mapping = useLive<MappingDocument>('mapping', now)?.payload;
  const obstacles = useLive<Obstacles>('obstacles', now)?.payload;
  const costmap = useLive<Costmap>('costmap', now)?.payload;
  const objects = useLive<Objects>('objects', now, 6000)?.payload;
  const poses = useLive<Poses>('poses', now)?.payload;
  const diagnostics = useLive<Diagnostics>('diagnostics', now, 5000)?.payload;
  const depth = useLive<Uint8Array, PictureDescription>('depth', now);
  const mapGrid = useLive<Uint8Array, GridDescription>('map_grid', now, MAP_AGE_MS);
  const map = useGridPicture(mapGrid, mapColour);
  const walls = useGridPicture(mapGrid, wallColour);
  const globalCostmap = useGridPicture(useLive<Uint8Array, GridDescription>('global_costmap', now, MAP_AGE_MS), costmapColour);
  const terrain = useTerrainPicture(useLive<Uint8Array, GridDescription>('terrain_grid', now));
  const mapCloud = useLive<Uint8Array, MapCloudDescription>('map_cloud', now, MAP_AGE_MS);
  const cloud = useStream<Uint8Array, CloudDescription>('cloud');
  const [stored, setView] = useStored<View>('dashboard.mapping.view', 'MAP');
  const view = VIEWS.includes(stored) ? stored : 'MAP';
  const [range, setRange] = useStored<number>('dashboard.mapping.range', 10);
  const [storedUp, setUp] = useStored<Up>('dashboard.mapping.up', 'ROVER UP');
  const up = UPS.includes(storedUp) ? storedUp : 'ROVER UP';
  const [storedLayers, setShown] = useStored<Shown>('dashboard.mapping.layers', FIRST_LAYERS);
  const shown = { ...FIRST_LAYERS, ...storedLayers };
  const locked = status?.read_only ?? false;
  const outlets = status?.link.streams;

  const wanted = ['mapping', 'poses', 'obstacles', 'costmap', 'objects'];
  if (view === 'MAP') {
    if (shown.map) wanted.push('map_grid');
    if (shown.global) wanted.push('global_costmap');
    if (shown.terrain) wanted.push('terrain_grid');
  }
  if (view === '3D MAP') wanted.push('map_cloud');
  if (view === 'DEPTH') wanted.push('depth');
  if (view === 'DETECTIONS') wanted.push('detections');
  usePageStreams(wanted, HEAVY, status);
  const before = useRef<View>(view);
  useEffect(() => {
    const own = OWN_STREAM[before.current];
    before.current = view;
    if (own && own !== OWN_STREAM[view] && !locked) void ask({ t: 'streams', set: { [own]: false } });
  }, [view]);

  const base = hello?.frames.base_frame ?? 'base_link';
  const mapFrame = hello?.frames.map_frame ?? 'map';
  const odomFrame = hello?.frames.odom_frame ?? 'odom';
  const turn = up === 'MAP UP' ? mapTurn(poses, [mapFrame, odomFrame]) : null;
  const component = (key: string) => status?.health?.components[key];
  const topic = (key: string) => status?.health?.topics.find((row) => row.key === key);
  const rate = (key: string) => {
    const row = topic(key);
    return row?.count ? `${fixed(row.hz, 1)} Hz` : row ? row.text : 'no status';
  };
  const reported = (needle: string) => diagnostics?.nodes.flatMap((node) => node.values).find(([key]) => key.toLowerCase().includes(needle))?.[1];
  const valid = depth?.description.valid !== undefined ? `${Math.round(depth.description.valid * 100)} %` : reported('pixels with a depth');
  const odometry = mapping?.odometry;
  const terrainList = obstacles?.terrain;
  const raised = terrainList?.rows.filter((row) => row[10] !== 1).length ?? 0;
  const drops = terrainList?.rows.filter((row) => row[10] === 1).length ?? 0;
  const sightings = objects?.sightings?.rows ?? [];
  const roverInMap = poses?.base_in[mapFrame];
  const notRunning = mapping && !odometry && !mapping.maps.map.publishers && !mapping.maps.cloud.publishers;
  const nothingDrawn = !map && !globalCostmap && !costmap?.grid && !(shown.terrain && terrain);
  const onePlace = !!odometry && !odometry.lost && !!mapping?.path && mapping.path.n <= 1 && !!mapping.maps.map.publishers;
  const decimation = status?.settings['depth.decimation'];
  const speckle = status?.settings['depth.speckle_px'];
  const set = (name: string, value: number) => void ask({ t: 'setting', name, value });

  return (
    <div className="grid-view">
      <div className="stage">
        <div className="stage-bar">
          <Choice options={[...VIEWS]} value={view} onChange={setView} />
          {view === 'DEPTH' && decimation !== undefined && (
            <span className="bar-item" title="HALF: every 2 x 2 pixels of the depth image become one before the filters (faster, less noise). FULL: every pixel (sharper edges, about three times the work on the rover).">
              DETAIL <Choice options={[...DETAILS]} value={decimation <= 1 ? 'FULL' : 'HALF'} onChange={(value) => !locked && set('depth.decimation', value === 'FULL' ? 1 : 2)} />
            </span>
          )}
          {view === 'DEPTH' && speckle !== undefined && (
            <span className="bar-item" title="Islands of depth smaller than 20 pixels (stray pixels that hang in the air) are taken out of the picture before the other filters.">
              <Toggle label="SPECKLE FILTER" on={speckle > 0} disabled={locked} onChange={(value) => set('depth.speckle_px', value ? 20 : 0)} />
            </span>
          )}
          <span className="note">
            {view === 'MAP'
              ? 'the map from above: drag to move, wheel to zoom; its layers on the right'
              : view === '3D MAP'
                ? "RTAB-Map's 3D map: drag to turn, wheel to zoom"
                : view === 'CLOUD'
                  ? 'one cloud of the depth camera, on request'
                  : view === 'DEPTH'
                    ? 'the D455 depth, filtered for this picture only'
                    : 'a picture of the D455'}
          </span>
        </div>
        {view === 'MAP' && odometry?.lost && (
          <div className="stage-alert" role="alert">
            ODOMETRY LOST for {fixed(odometry.lost_s, 1)} s · the map stands still · point the camera back at a place it has seen (things with texture, not a bare wall) and move slower
          </div>
        )}
        {view === 'MAP' && onePlace && (
          <div className="stage-hint">
            One place in the map so far: this is a single view from where mapping started. Move the camera slowly (a new place every 0.1 m or 6°): the map grows, and what is seen again from elsewhere gets cleaned.
          </div>
        )}
        {view === 'MAP' ? (
          <div className="stage-map">
          <TopDown
            range={range}
            viewFrame={base}
            base={base}
            poses={poses}
            turn={turn}
            fixed={[mapFrame, odomFrame]}
            onRange={setRange}
            map={shown.map ? map : null}
            walls={shown.map && (shown.global || shown.local) ? walls : null}
            globalCostmap={shown.global ? globalCostmap : null}
            costmap={shown.local ? costmap?.grid : null}
            terrain={shown.terrain ? terrain : null}
            noGo={shown.noGo ? obstacles?.no_go : null}
            path={shown.path ? mapping?.path : null}
            obstacles={shown.obstacles && terrainList ? [{ frame: terrainList.frame, rows: terrainList.rows }] : []}
            objects={shown.objects && objects?.map ? { frame: objects.map.frame, objects: objects.map.objects } : null}
            markers={shown.markers ? objects?.markers : null}
          />
          {notRunning && nothingDrawn && <NoMap odometryTopic={mapping.topics.odometry} mapTopic={mapping.maps.map.topic} />}
          {!notRunning && !map && shown.map && mapping?.maps.map.publishers ? <div className="stage-wait">RTAB-Map runs: waiting for its map ({partText(mapping.maps.map)})</div> : null}
          </div>
        ) : view === '3D MAP' ? (
          mapCloud ? (
            <CloudView frame={mapCloud} map cell={map?.d.res ?? 0.05} rover={roverInMap && mapCloud.description.frame === mapFrame ? [roverInMap[0], roverInMap[1], 0] : null} />
          ) : notRunning ? (
            <div className="stage-map">
              <NoMap odometryTopic={mapping.topics.odometry} mapTopic={mapping.maps.map.topic} />
            </div>
          ) : (
            <div className="picture-empty">No 3D map: {partText(mapping?.maps.cloud)}</div>
          )
        ) : view === 'CLOUD' ? (
          cloud ? <CloudView frame={cloud} /> : <div className="picture-empty">No point cloud yet: ask for one on the right.</div>
        ) : (
          <Picture stream={view === 'DEPTH' ? 'depth' : 'detections'} label={view === 'DEPTH' ? 'DEPTH' : 'CAMERA WITH DETECTIONS'} status={status} now={now} />
        )}
      </div>
      <div className="side">
        <Panel title="MAPPING" right={component('mapping')?.state.toUpperCase() ?? ''}>
          {!mapping && <div className="note">No mapping status from the rover.</div>}
          {notRunning && (
            <div className="note tone-warn">
              RTAB-Map does not run: no odometry on {mapping.topics.odometry}, no map on {mapping.maps.map.topic}. Start it with bench.launch.py (camera on a table) or mapping.launch.py (on the rover). The terrain, its obstacles and the local costmap do not need it.
            </div>
          )}
          <Readout
            label="ODOMETRY"
            value={!odometry ? `none · ${topic('odometry')?.text ?? '—'}` : odometry.lost ? `LOST for ${fixed(odometry.lost_s, 1)} s` : `tracking · ${rate('odometry')}`}
            tone={odometry?.lost ? 'tone-bad' : !odometry ? 'tone-warn' : ''}
          />
          <Readout label="POSITION" value={odometry && !odometry.lost ? `x ${fixed(odometry.x, 2)} y ${fixed(odometry.y, 2)} m · ${fixed(odometry.yaw, 0)}° in ${odometry.frame}` : '—'} />
          <Readout label="SPEED" value={odometry && !odometry.lost ? `${fixed(odometry.speed, 2)} m/s · turning ${fixed(odometry.turn, 0)}°/s` : '—'} />
          <Readout label="MAP" value={partText(mapping?.maps.map)} />
          <Readout label="KNOWN / OCCUPIED" value={mapping?.maps.map.grid ? `${fixed(mapping.maps.map.grid.known_m2, 1)} m² / ${fixed(mapping.maps.map.grid.occupied_m2, 1)} m²` : '—'} />
          <Readout label="PLACES / PATH" value={mapping?.path ? `${mapping.path.n} ${mapping.path.n === 1 ? 'place' : 'places'} · ${fixed(mapping.path.length_m, 1)} m` : '—'} />
          <Readout label="3D MAP" value={partText(mapping?.maps.cloud)} />
          {map?.d.factor && map.d.factor > 1 ? <div className="note">The map is sent coarser: {map.d.factor} × {map.d.factor} cells as one (the highest of them), {map.d.of?.[0]} × {map.d.of?.[1]} cells on the rover.</div> : null}
        </Panel>
        <Panel title="COSTMAPS" right={component('costmaps')?.state.toUpperCase() ?? ''}>
          <Readout
            label="LOCAL"
            value={costmap?.grid ? `${costmap.grid.w} × ${costmap.grid.h} cells of ${fixed(costmap.grid.res * 100, 0)} cm · ${costmap.grid.lethal} lethal` : partText(mapping?.maps.local)}
            tone={costmap?.grid?.lethal ? 'tone-warn' : ''}
          />
          <Readout label="GLOBAL" value={partText(mapping?.maps.global)} />
          <Readout label="GLOBAL, OCCUPIED" value={mapping?.maps.global.grid ? `${fixed(mapping.maps.global.grid.occupied_m2, 1)} m²` : '—'} />
          <div className="note">Nav2&apos;s costmaps: red where the rover would touch an obstacle, orange the margin around it. Steps, steep or rough ground and drops are obstacles.</div>
        </Panel>
        {view === 'MAP' && (
          <Panel title="LAYERS" right="stays in this browser">
            {LAYERS.map(([key, label, colour]) => (
              <div className="controls-row" key={key}>
                <Toggle label={label} on={shown[key] ?? false} onChange={(on) => setShown({ ...shown, [key]: on })} />
                <span className="swatch" style={{ background: colour }} />
              </div>
            ))}
            <div className="legend">
              map: <span style={{ color: C.bright }}>■ occupied</span> <span style={{ color: '#1d6a72' }}>■ free</span> <span style={{ color: C.off }}>□ not seen</span> · costmaps: <span style={{ color: C.bad }}>■ the rover would touch</span> <span style={{ color: C.warn }}>■ margin</span> · obstacles: solid = raised, dashed = drop
            </div>
            <div className="controls-row">
              <Choice options={[...UPS]} value={up} onChange={setUp} />
            </div>
            {up === 'MAP UP' && !turn && <div className="note tone-warn">MAP UP needs the rover&apos;s pose in {mapFrame} or {odomFrame}: shown ahead up.</div>}
            <div className="controls-row">
              <span>RANGE</span>
              <Choice options={RANGES} value={range} onChange={setRange} unit=" m" />
              {!RANGES.includes(range) && <span className="note">now {fixed(range, 1)} m</span>}
            </div>
          </Panel>
        )}
        <Panel title="TERRAIN" right={component('terrain')?.state.toUpperCase() ?? ''}>
          {!terrainList && <div className="note">No obstacles from the depth camera: {component('terrain')?.text ?? 'no status from the rover'}</div>}
          <Readout
            label="CLOSEST OBSTACLE"
            value={terrainList?.closest ? `${fixed(terrainList.closest.range, 2)} m at ${fixed(terrainList.closest.bearing, 0)}° (${KIND[terrainList.closest.kind] ?? '?'})` : terrainList ? 'none' : '—'}
            tone={terrainList?.closest && terrainList.closest.range < 1 ? 'tone-warn' : ''}
          />
          <Readout label="RAISED / DROPS" value={terrainList ? `${raised} / ${drops}` : '—'} />
          <Readout label="CELLS STEP / SLOPE / ROUGH" value={reported('cells raised (step')?.replace(/^\d+ \((.*)\)$/, '$1') ?? '—'} />
          <Readout label="OUTPUT" value={terrainList ? (terrainList.degraded ? 'DEGRADED: an input is missing' : 'inputs fresh') : '—'} tone={terrainList?.degraded ? 'tone-warn' : ''} />
          <Readout label="NO-GO CELLS IN VIEW" value={obstacles?.no_go ? obstacles.no_go.cells_cm.length / 2 : '—'} tone={obstacles?.no_go?.cells_cm.length ? 'tone-bad' : ''} />
          <Readout label="D455 COLOUR / DEPTH" value={`${rate('colour_info')} / ${rate('depth_info')}`} />
          <Readout label="PIXELS WITH A DEPTH" value={valid ?? '—'} />
        </Panel>
        <Panel title="STREAMS FROM THE ROVER" right={locked ? 'LOCKED' : ''}>
          {(['map_grid', 'global_costmap', 'map_cloud', 'terrain_grid', 'depth', 'detections'] as const).map((name) => (
            <div className="controls-row" key={name}>
              <Toggle label={name.toUpperCase().replace('_', ' ')} on={outlets?.[name]?.on ?? false} disabled={locked || !outlets} onChange={(on) => ask({ t: 'streams', set: { [name]: on } })} hint={locked ? 'read-only in AUTONOMOUS' : ''} />
              <span className="note">{outlets?.[name]?.on ? `${fixed(outlets[name].fps, 1)} fps · ${Math.round(outlets[name].bps / 1000)} kbit/s` : 'off'}</span>
            </div>
          ))}
          <div className="controls-row">
            <button type="button" disabled={locked} onClick={() => ask({ t: 'cloud' }).then((reply) => reply.ok && setView('CLOUD'))}>
              REQUEST POINT CLOUD
            </button>
            <span className="note">one cloud of the depth camera, at most 5000 points</span>
          </div>
        </Panel>
        <Panel title="DETECTIONS" right={objects?.sightings ? `${sightings.length} now` : ''}>
          {!objects?.sightings && <div className="note">No detections from the detector.</div>}
          {sightings.length > 0 && (
            <table className="table">
              <thead>
                <tr>
                  <th>class</th>
                  <th>score</th>
                  <th>distance</th>
                  <th>bearing</th>
                </tr>
              </thead>
              <tbody>
                {sightings.slice(0, 10).map((row, i) => (
                  <tr key={i}>
                    <td>{row.cls}</td>
                    <td className="cell-number">{fixed(row.score, 2)}</td>
                    <td className="cell-number">{row.range === null ? 'bearing only' : fixed(row.range, 2) + ' m'}</td>
                    <td className="cell-number">{row.bearing === null ? '—' : fixed(row.bearing, 0) + '°'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {objects?.sightings && sightings.length > 0 && (
            <div className="note">
              {objects.sightings.frame === objects.sightings.reported_in
                ? `no bearing: TF has no transform from ${objects.sightings.reported_in} to the rover or the camera body`
                : `distance from the camera · bearing in ${objects.sightings.frame}, left positive`}
            </div>
          )}
        </Panel>
        <Panel title="TERRAIN GRID" className="panel-map">
          {terrain ? (
            <TopDown range={3.5} ahead={0.08} viewFrame={terrain.d.frame} base={base} poses={poses} terrain={terrain} />
          ) : (
            <div className="note">{outlets?.terrain_grid?.on ? 'No terrain grid has arrived.' : 'The terrain grid stream is switched off (LAYERS: TERRAIN GRID, or the switch above).'}</div>
          )}
        </Panel>
      </div>
    </div>
  );
}

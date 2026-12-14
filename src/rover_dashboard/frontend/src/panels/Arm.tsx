import { useState } from 'react';
import { keyNames, useArmKeys, type ArmAction } from '../arm';
import { CAMERA_TILES, missingText } from '../cameras';
import { fixed } from '../format';
import { ask, useHello, useLive, usePageStreams } from '../hooks';
import { link } from '../link/connection';
import { useCell, useStored } from '../link/store';
import type { Cameras, JointRow, Manipulator, ManipulatorOn, Status } from '../link/types';
import { Choice, HoldButton, Panel, Readout } from '../widgets/basics';
import { VideoCanvas } from '../widgets/VideoCanvas';

// ARM: the rover's robot arm. Each joint moves while its key or its button is held, at the speed level set;
// a camera of the operator's choice beside it. The rover takes a motion only after ENABLE, from one browser
// at a time, and stops the joints when this browser's reports stop (rover_dashboard/manipulator.py). Until
// the arm's joints are named on the rover (parameter arm.joints) nothing is sent and the page says what is
// missing. ("Arming" on the TRAVERSAL page is another thing: it switches the wheel motors on.)

function who(name: string, you?: string): string {
  if (!name) return 'nobody';
  return name === you ? 'THIS BROWSER' : `another browser (${name})`;
}

function Joint({ row, index, disabled, hold }: { row: JointRow; index: number; disabled: boolean; hold: (joint: number, direction: 1 | -1, on: boolean) => void }) {
  const [name, share, held, position] = row;
  const [plus, minus] = keyNames(index);
  const part = Math.max(-1, Math.min(1, share));
  return (
    <div className="joint">
      <span className="joint-name" title={position === null ? name : `${name} · position as the arm reports it: ${position}`}>
        <span className="joint-number">{index + 1}</span> {name}
        {position !== null && <span className="joint-position">{fixed(position, 3)}</span>}
      </span>
      <HoldButton label={minus ? `− ${minus}` : '−'} held={held < 0} disabled={disabled} onHold={(on) => hold(index, -1, on)} hint={`hold: ${name} the − way${minus ? ` (key ${minus})` : ''}`} />
      <span className="hud-wheel-bar">
        <span className={part < 0 ? 'hud-wheel-fill hud-wheel-back' : 'hud-wheel-fill'} style={{ left: `${50 + Math.min(0, part) * 50}%`, width: `${Math.abs(part) * 50}%` }} />
      </span>
      <HoldButton label={plus ? `+ ${plus}` : '+'} held={held > 0} disabled={disabled} onHold={(on) => hold(index, 1, on)} hint={`hold: ${name} the + way${plus ? ` (key ${plus})` : ''}`} />
      <span className="joint-value" title="share of the joint's full speed sent now">
        {Math.round(part * 100)}%
      </span>
    </div>
  );
}

function NotSetUp({ arm }: { arm: Manipulator & { available: false } }) {
  return (
    <div className="setup">
      <div className="setup-title">THE ARM IS NOT SET UP</div>
      <div>{arm.reason}</div>
      <div className="setup-list">
        <div>What the rover needs to know, in rover_dashboard&apos;s dashboard.yaml:</div>
        <div>
          <b>arm.joints</b> the joints in order, by the names the arm&apos;s driver uses (at most {arm.max_joints}), for example base, shoulder, elbow, wrist_pitch, wrist_roll, gripper
        </div>
        <div>
          <b>arm.command_topic</b> ({arm.command_topic || '—'}) where the arm&apos;s driver listens: sensor_msgs/JointState, name = the joints, velocity = share of full speed, −1 .. 1
        </div>
        <div>
          <b>arm.state_topic</b> ({arm.state_topic || 'none'}) the arm&apos;s joint positions, if it reports them
        </div>
      </div>
      <div className="note">Nothing is published for the arm until then. The message above is a proposal: the arm&apos;s driver has to take it and has to stop every joint at its end.</div>
    </div>
  );
}

export function Arm({ status, now }: { status?: Status; now: number }) {
  const hello = useHello();
  const arm = useLive<Manipulator>('manipulator', now, 2500)?.payload;
  const cameras = useLive<Cameras>('cameras', now, 5000)?.payload;
  const told = useCell(link.armReply);
  const connected = useCell(link.state).phase === 'open';
  const locked = status?.read_only ?? false;
  const tiles = hello?.cameras?.length ? hello.cameras : CAMERA_TILES;
  const [stored, setCamera] = useStored<string>('dashboard.arm.camera', tiles[0].stream);
  const tile = tiles.find((entry) => entry.stream === stored) ?? tiles[0];
  const [refused, setRefused] = useState<{ text: string; at: number } | null>(null);
  usePageStreams([tile.stream, 'manipulator', 'cameras'], [tile.stream, 'cameras'], status);

  const on: ManipulatorOn | undefined = arm?.available ? arm : undefined;
  const usable = !!on && !locked && connected;
  const act = (action: ArmAction) => {
    if (!usable) return;
    void ask(action.t === 'enable' ? { t: 'manipulator', action: 'enable', on: action.on } : { t: 'manipulator', action: 'speed', level: action.level }).then((reply) => {
      if (!reply.ok) setRefused({ text: reply.reason, at: Date.now() });
    });
  };
  const hold = useArmKeys({
    enabled: usable,
    joints: on?.joints.length ?? 0,
    armEnabled: on?.enabled ?? false,
    levels: on?.levels ?? 5,
    send: (held) => link.tell({ t: 'manipulator', action: 'jog', held }),
    onAction: act,
  });

  const source = cameras?.tiles.find((entry) => entry.stream === tile.stream)?.source;
  const topic = tile.topic || source?.topic || '';
  const word = !arm ? 'NO DATA' : !arm.available ? 'NOT SET UP' : locked ? 'LOCKED' : arm.enabled ? 'ENABLED' : 'DISABLED';
  const tone = !arm ? 'hud-off' : !arm.available ? 'hud-warn' : locked ? 'hud-warn' : arm.enabled ? 'hud-good' : 'hud-off';
  const jogRefusal = told && !told.ok ? told.reason : '';
  const askRefusal = refused && Date.now() - refused.at < 8000 ? refused.text : '';
  const short = (stream: string, label: string) => (stream === 'drive_video' ? 'DRIVE' : stream === 'd455_video' ? 'D455' : label.replace('CAMERA ', 'CAM '));
  return (
    <div className="grid-view">
      <div className="stage">
        <div className="stage-bar">
          <span className="note">CAMERA</span>
          <Choice options={tiles.map((entry) => short(entry.stream, entry.label))} value={short(tile.stream, tile.label)} onChange={(label) => setCamera(tiles.find((entry) => short(entry.stream, entry.label) === label)?.stream ?? tiles[0].stream)} />
          <span className="note">the picture beside the arm&apos;s controls: choose the camera that sees the arm</span>
        </div>
        <div className="arm-video">
          <VideoCanvas stream={tile.stream} label={tile.label} now={now} outlet={status?.link.streams[tile.stream]} topic={topic} locked={locked} missing={missingText(tile.stream, tile.label, topic, source)} />
        </div>
        <div className="key-hints arm-keys">
          <span>
            <kbd>Q</kbd>
            <kbd>W</kbd>
            <kbd>E</kbd>
            <kbd>R</kbd>
            <kbd>T</kbd>
            <kbd>Y</kbd> joints 1 to 6 the + way
          </span>
          <span>
            <kbd>A</kbd>
            <kbd>S</kbd>
            <kbd>D</kbd>
            <kbd>F</kbd>
            <kbd>G</kbd>
            <kbd>H</kbd> the − way
          </span>
          <span>
            <kbd>Enter</kbd> enable / disable
          </span>
          <span>
            <kbd>Space</kbd> disable: stop
          </span>
          <span>
            <kbd>1</kbd>…<kbd>5</kbd> speed level
          </span>
          <span>a joint moves only while its key or button is held</span>
        </div>
      </div>
      <div className="side">
        <Panel title="ROBOT ARM" right={<span className={`hud-badge ${tone}`}>{word}</span>}>
          {!arm && <div className="note">{connected ? 'No arm read-outs from the rover yet.' : 'No connection to the rover.'}</div>}
          {arm && !arm.available && <NotSetUp arm={arm} />}
          {on && (
            <>
              {locked && <div className="lock-note">AUTONOMOUS: the rover takes no arm request from this dashboard.</div>}
              <div className="arm-state">
                <button type="button" className={on.enabled ? 'arm-button arm-button-on' : 'arm-button'} disabled={!usable} onClick={() => act({ t: 'enable', on: !on.enabled })} title="Enter · Space disables">
                  {on.enabled ? 'DISABLE' : 'ENABLE'}
                </button>
                <span className="hud-speed">
                  <span className="hud-label">SPEED</span>
                  <button type="button" className="hud-step" disabled={!usable || on.level <= 1} onClick={() => act({ t: 'speed', level: on.level - 1 })}>
                    −
                  </button>
                  <b>
                    {on.level} / {on.levels}
                  </b>
                  <button type="button" className="hud-step" disabled={!usable || on.level >= on.levels} onClick={() => act({ t: 'speed', level: on.level + 1 })}>
                    +
                  </button>
                  <span className="note">{Math.round((100 * on.level) / on.levels)} % of full speed</span>
                </span>
              </div>
              <Readout label="MOVED BY" value={who(on.operator, hello?.you)} tone={on.operator && on.operator !== hello?.you ? 'tone-warn' : ''} />
              <Readout label="ENABLED BY" value={who(on.owner, hello?.you)} />
              <Readout label="SENDING" value={on.publishing ? `commands on ${on.command_topic}` : 'nothing: the arm is not being moved'} />
              <Readout label="JOINT POSITIONS" value={on.state === 'reported' ? `reported on ${on.state_topic}` : on.state_topic ? `none on ${on.state_topic}` : 'no topic set'} tone={on.state === 'reported' ? '' : 'tone-warn'} />
              {(jogRefusal || askRefusal) && <div className="hud-alert hud-bad-text">REFUSED: {jogRefusal || askRefusal}</div>}
              {on.notice && <div className="hud-alert hud-warn-text">{on.notice}</div>}
            </>
          )}
        </Panel>
        {on && (
          <Panel title="JOINTS" right={`${on.joints.length} · hold to move`}>
            {on.joints.map((row, index) => (
              <Joint key={row[0]} row={row} index={index} disabled={!usable || !on.enabled} hold={hold} />
            ))}
            <div className="note">
              {on.enabled ? 'Hold a button or its key: the joint moves while it is held and stops when it is let go.' : 'Press ENABLE first: a disabled arm takes no motion.'} The bar is the share of the joint&apos;s full speed sent now.
            </div>
          </Panel>
        )}
        <Panel title="SAFETY">
          <div className="check">
            <span className="check-yes">■</span>
            <span className="check-what">hold to move</span>
            <span className="check-how">a joint stops when its key or button is let go</span>
          </div>
          <div className="check">
            <span className="check-yes">■</span>
            <span className="check-what">dead man</span>
            <span className="check-how">the joints stop when this browser&apos;s reports stop for {on ? fixed(on.hold_s, 1) : '0.5'} s (link lost, tab frozen)</span>
          </div>
          <div className="check">
            <span className="check-yes">■</span>
            <span className="check-what">one operator</span>
            <span className="check-how">one browser moves the arm at a time; when it goes away the arm is stopped and disabled</span>
          </div>
          <div className="check">
            <span className="check-yes">■</span>
            <span className="check-what">AUTONOMOUS</span>
            <span className="check-how">no arm request is taken; entering the mode stops and disables the arm here</span>
          </div>
          <div className="check">
            <span className="check-no">□</span>
            <span className="check-what">joint limits</span>
            <span className="check-how">not known to the dashboard: the arm&apos;s own controller has to stop a joint at its end</span>
          </div>
        </Panel>
      </div>
    </div>
  );
}

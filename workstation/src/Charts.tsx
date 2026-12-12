import { useEffect, useMemo, useRef, useState } from 'react';
import { init, use } from 'echarts/core';
import type { EChartsType } from 'echarts/core';
import { LineChart, ScatterChart } from 'echarts/charts';
import type { LineSeriesOption } from 'echarts/charts';
import {
  AxisPointerComponent, BrushComponent, DataZoomComponent, GridComponent,
  MarkAreaComponent, MarkLineComponent, TooltipComponent,
} from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';

import type { Channel, Incident } from './api';
import { chartSlots, reduceRows } from './chart-data';
import type { ChartRow } from './chart-data';
import { channelName, clockLabel, displayName, number } from './format';

use([
  LineChart, ScatterChart, AxisPointerComponent, BrushComponent, DataZoomComponent,
  GridComponent, MarkAreaComponent, MarkLineComponent, TooltipComponent, CanvasRenderer,
]);

const CHART_LEFT = 194;
const PALETTE = ['#79b4c6', '#90bca6', '#d2a778', '#a9b7db', '#b8b088', '#a4c4d4'];
const REGIME: Record<string, number> = { unknown: 0, transition: 1, off_or_offloaded: 2, loaded: 3 };
type Strip = { label: string; unit: string; key: string; digital?: boolean; values: (row: ChartRow) => number | null };

export function Charts({
  rows, channels, incidents = [], scoring = false, inspect,
}: {
  rows: ChartRow[]; channels: Channel[]; incidents?: Incident[]; scoring?: boolean;
  inspect?: (row: ChartRow) => void;
}) {
  const element = useRef<HTMLDivElement>(null);
  const chart = useRef<EChartsType | null>(null);
  const current = useRef<(ChartRow | null)[]>([]);
  const zoom = useRef<{ start: number; end: number }>({ start: 0, end: 100 });
  const callback = useRef(inspect);
  const [selected, choose] = useState<number | null>(null);
  const [brush, setBrush] = useState('No range selected');
  const [brushing, setBrushing] = useState(false);
  const strips = useMemo<Strip[]>(() => [
    ...(scoring ? [{ label: 'Anomaly score', unit: 'score', key: 'score', values: (row: ChartRow) => row.score }] : []),
    ...channels.map(channel => ({
      label: channelName(channel), unit: channel.unit, key: channel.name,
      digital: channel.kind === 'digital',
      values: (row: ChartRow) => row.codes[channel.name] ? null : row.signals[channel.name] ?? null,
    })),
    ...(scoring ? [
      { label: 'Operating regime', unit: '', key: 'regime', digital: true, values: (row: ChartRow) => REGIME[row.regime] ?? 0 },
      { label: 'Telemetry quality', unit: '', key: 'quality', digital: true, values: (row: ChartRow) => row.flag ? 1 : 0 },
    ] : []),
  ], [channels, scoring]);

  const reduced = useMemo(() => reduceRows(rows, channels.map(channel => channel.name)), [rows, channels]);

  useEffect(() => { callback.current = inspect; }, [inspect]);
  useEffect(() => {
    if (!element.current) return;
    const instance = init(element.current, undefined, { renderer: 'canvas', useDirtyRect: true });
    chart.current = instance;
    const observer = new ResizeObserver(() => instance.resize());
    observer.observe(element.current);
    instance.on('click', event => {
      const row = current.current[event.dataIndex];
      if (row) { choose(row.position); callback.current?.(row); }
    });
    instance.on('datazoom', event => {
      const action = event as { start?: number; end?: number; batch?: { start: number; end: number }[] };
      const span = action.batch?.[0] ?? action;
      if (span.start !== undefined && span.end !== undefined) zoom.current = { start: span.start, end: span.end };
    });
    instance.on('brushEnd', event => {
      const area = (event as { areas?: { coordRange?: [number, number] }[] }).areas?.[0];
      const a = area?.coordRange?.[0];
      const b = area?.coordRange?.[1];
      const first = a === undefined ? null : current.current[Math.round(a)];
      const last = b === undefined ? null : current.current[Math.round(b)];
      setBrush(first && last ? clockLabel(first.label) + ' to ' + clockLabel(last.label) : 'Range cleared');
    });
    return () => { observer.disconnect(); instance.dispose(); chart.current = null; };
  }, []);

  useEffect(() => {
    const instance = chart.current;
    if (!instance || instance.isDisposed()) return;
    const slots = chartSlots(reduced);
    current.current = slots;
    const names = slots.map((_, index) => index.toString());
    const indexes = strips.map((_, i) => i);
    const overlays = incidents.flatMap<[{ xAxis: number }, { xAxis: number }]>(incident => {
      const first = slots.findIndex(row => row !== null && row.clock >= incident.start && row.clock <= incident.end);
      let last = first;
      for (let i = first + 1; i < slots.length && first >= 0; i++) {
        const row = slots[i];
        if (row && row.clock > incident.end) break;
        if (row && row.clock >= incident.start) last = i;
      }
      return first < 0 ? [] : [[{ xAxis: first }, { xAxis: last }]];
    });
    const threshold = rows.at(-1)?.threshold;
    const gapLines = slots.flatMap((row, i) => row === null ? [{ xAxis: i }] : []).slice(-128);
    const series: LineSeriesOption[] = strips.map((strip, i) => {
      const score = strip.key === 'score';
      const color = score ? '#F0A333' : PALETTE[(score ? i : i + 1) % PALETTE.length]!;
      return {
        id: strip.key, name: strip.label, type: 'line', xAxisIndex: i, yAxisIndex: i,
        symbol: 'circle', symbolSize: 5, showSymbol: rows.length <= 2,
        connectNulls: false, sampling: 'none', step: strip.digital ? 'end' : undefined,
        lineStyle: { color, width: 1.5 }, itemStyle: { color },
        data: slots.map(row => row ? strip.values(row) : null),
        markLine: {
          silent: true, animation: false, symbol: 'none', label: { show: false },
          lineStyle: { color: '#C93D3D', type: 'dashed' },
          data: [...gapLines, ...(score && threshold != null ? [{ yAxis: threshold, lineStyle: { color: '#F0A333' } }] : [])],
        },
        ...(score && overlays.length ? { markArea: {
          silent: true, label: { show: false }, itemStyle: { color: 'rgba(201,61,61,0.21)' }, data: overlays,
        } } : {}),
      };
    });
    const height = heightFor(strips.length, scoring);
    const usable = height - 48;
    const ratio = usable / Math.max(1, strips.length);
    instance.setOption({
      animation: false, textStyle: { fontFamily: 'IBM Plex Mono', color: '#A1A7AE' },
      grid: strips.map((_, i) => ({ left: CHART_LEFT, right: 26, outerBoundsMode: 'none', top: Math.round(ratio * i) + 9,
        height: Math.max(22, Math.round(ratio) - 16), show: true, backgroundColor: '#14181b', borderColor: '#30373d' })),
      xAxis: strips.map((_, i) => ({
        gridIndex: i, type: 'category', data: names, boundaryGap: false, axisTick: { show: false },
        axisLine: { lineStyle: { color: '#414952' } }, splitLine: { show: false },
        axisLabel: { show: i === strips.length - 1, color: '#A1A7AE', fontSize: 10,
          formatter: (label: string) => slots[Number(label)] ? clockLabel(slots[Number(label)]!.label).slice(11) : '' },
      })),
      yAxis: strips.map((strip, i) => ({
        gridIndex: i, type: 'value', scale: !strip.digital, splitNumber: 2,
        minInterval: strip.digital ? 1 : undefined,
        min: strip.digital ? 0 : undefined,
        max: strip.key === 'regime' ? 3 : strip.digital ? 1 : undefined,
        name: strip.label + (strip.unit ? ' [' + strip.unit + ']' : ''),
        nameLocation: 'middle', nameRotate: 0, nameGap: 44,
        nameTextStyle: { color: '#D5D9DE', align: 'right', fontSize: 10 },
        axisLabel: { fontSize: 9, color: '#A1A7AE', hideOverlap: true, formatter: (n: number) => number(n, 5) },
        splitLine: { lineStyle: { color: '#293138' } },
      })),
      axisPointer: { link: [{ xAxisIndex: 'all' }], label: { show: false } },
      tooltip: { trigger: 'axis', renderMode: 'richText', confine: true, transitionDuration: 0,
        backgroundColor: '#1C2126', borderColor: '#414952', textStyle: { color: '#E6E8E9', fontSize: 11 },
        axisPointer: { lineStyle: { color: '#A1A7AE' } },
        formatter: (item: unknown) => {
          const point = (Array.isArray(item) ? item[0] : item) as { dataIndex?: number } | undefined;
          const row = point?.dataIndex === undefined ? null : slots[point.dataIndex];
          if (!row) return 'Telemetry gap';
          return [clockLabel(row.label), ...strips.map(strip =>
            strip.label + '   ' + formatted(strip, row)),
          ].join('\n');
        },
      },
      brush: { toolbox: [], xAxisIndex: indexes, brushLink: 'all', throttleType: 'debounce', throttleDelay: 100 },
      dataZoom: [
        { type: 'inside', xAxisIndex: indexes, ...zoom.current, filterMode: 'none' },
        { id: 'window', type: 'slider', xAxisIndex: indexes, ...zoom.current, filterMode: 'none',
          left: CHART_LEFT, right: 26, bottom: 4, height: 16, showDetail: false, showDataShadow: false,
          backgroundColor: '#1C2126', borderColor: '#414952', fillerColor: 'rgba(240,163,51,0.19)' },
      ],
      series,
    }, { replaceMerge: ['series', 'grid', 'xAxis', 'yAxis'] });
    instance.resize();
  }, [rows, reduced, strips, incidents, scoring]);

  function toggleBrush() {
    chart.current?.dispatchAction({ type: 'takeGlobalCursor', key: 'brush',
      brushOption: { brushType: brushing ? false : 'lineX', brushMode: 'single' } });
    setBrushing(!brushing);
  }

  const row = rows.find(item => item.position === selected) ?? rows.at(-1);
  return <section className="chart-wrap" aria-label="Synchronized chart panes">
    <div className="panel-head">
      <h2>{scoring ? 'Synchronized replay' : 'Channel plots'}</h2>
      <div className="inline">
        <span className="count mono" data-retained={rows.length} data-plotted={reduced.length}>{rows.length.toLocaleString()} retained{reduced.length < rows.length ? ' / ' + reduced.length.toLocaleString() + ' plotted' : ''}</span>
        <button className="compact" onClick={toggleBrush} aria-pressed={brushing} disabled={rows.length < 2}>Brush</button>
        <button className="compact" onClick={() => chart.current?.dispatchAction({ type: 'dataZoom', start: 0, end: 100 })}>Reset zoom</button>
      </div>
    </div>
    {rows.length === 0 && <p className="chart-empty">Waiting for the first observation. Start replay or step once.</p>}
    <div className="plot" ref={element} role="img" aria-label={strips.map(strip => strip.label).join(', ')}
      style={{ height: heightFor(strips.length, scoring) }} />
    <div className="chart-foot">
      <label>Inspect observation <input type="range" min="0" max={Math.max(0, rows.length - 1)}
        disabled={!rows.length} value={row ? Math.max(0, rows.indexOf(row)) : 0}
        onChange={event => {
          const item = rows[Number(event.currentTarget.value)];
          if (item) { choose(item.position); inspect?.(item); }
        }} /></label>
      <span className="mono">{row ? clockLabel(row.label) : 'No observation'}</span>
      <span title={brush} className="chart-brush">{brush}</span>
    </div>
    {row && <div className="chart-values" role="group" aria-label="Selected numerical values">
      {strips.map(strip => <span key={strip.key}>{strip.label} <strong className="mono">{formatted(strip, row)}</strong></span>)}
    </div>}
  </section>;
}

const formatted = (strip: Strip, row: ChartRow) => strip.key === 'regime'
  ? displayName(row.regime)
  : strip.key === 'quality' ? row.flag ? 'Flagged' : 'Usable'
  : number(strip.values(row), 5) + (strip.unit && strip.unit !== '1' ? ' ' + strip.unit : '');

const heightFor = (strips: number, scoring: boolean) => Math.max(224, strips * (scoring ? 63 : 77) + 48);

import { finite, object } from './api';
import type { Channel } from './api';

export const displayName = (name: string) => name.replaceAll('_', ' ').replace(/^./, char => char.toUpperCase());
export const number = (x: unknown, digits = 3): string =>
  finite(x) ? new Intl.NumberFormat('en-US', { maximumFractionDigits: digits }).format(x) : 'Unavailable';
export const short = (x: string | null | undefined) => x ? x.slice(0, 12) : 'Unavailable';
export const value = (x: unknown) => x === null || x === undefined ? 'Unavailable'
  : typeof x === 'number' ? number(x) : typeof x === 'boolean' ? x ? 'Yes' : 'No'
  : typeof x === 'string' ? x : JSON.stringify(x);

export const quality = ['Valid', 'Missing', 'Non-numeric', 'Non-finite', 'Invalid digital', 'Out of range'];

export const detectorName = (name: string): string => {
  if (name.startsWith('tcn-autoencoder-')) return 'TCN autoencoder · ' + name.slice(16);
  return ({
    mad: 'Robust MAD', ewma: 'EWMA', pca: 'PCA', 'isolation-forest': 'Isolation Forest',
    'tcn-autoencoder': 'TCN autoencoder', constant: 'Constant', 'seeded-random': 'Seeded random',
  } as Record<string, string>)[name] ?? name;
};

export function clockText(coordinate: number | null | undefined, synthetic = false) {
  if (!finite(coordinate) || Math.abs(coordinate) > 253402300799) return 'Unavailable';
  const clock = new Date(coordinate * 1000).toISOString().slice(0, 19).replace('T', ' ');
  return synthetic ? clock + 'Z' : clock;
}

export const clockLabel = (source: string) => source.replace('T', ' ').replace(/\+00:00$/, 'Z');
export const channelName = (channel: Channel) => ({
  TP2: 'TP2 pressure', TP3: 'TP3 pressure', H1: 'H1 pressure', DV_pressure: 'Discharge pressure',
  Reservoirs: 'Reservoir pressure', Oil_temperature: 'Oil temperature', Motor_current: 'Motor current',
  COMP: 'Compressor valve', DV_eletric: 'Outlet valve',
} as Record<string, string>)[channel.source] ?? displayName(channel.name);
export const dict = (item: unknown) => object(item) ? item : {};

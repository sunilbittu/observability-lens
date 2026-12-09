import { expect, it } from 'vitest';
import { chartData } from './metrics';

it('keeps services separate and breaks the line across missing telemetry', () => {
  const result = chartData([
    { service: 'payments', bucket: '2026-12-08T12:00:00Z', avg: 10 },
    { service: 'payments', bucket: '2026-12-08T12:10:00Z', avg: 20 },
    { service: 'inventory', bucket: '2026-12-08T12:00:00Z', avg: 30 },
  ], 'avg', 60);
  expect(result.services).toEqual(['inventory', 'payments']);
  expect(result.points).toHaveLength(3);
  expect(result.points[0]).toMatchObject({ s0: 30, s1: 10 });
  expect(result.points[1].s0).toBeUndefined();
  expect(result.points[1].s1).toBeUndefined();
  expect(result.points[2].s1).toBe(20);
});

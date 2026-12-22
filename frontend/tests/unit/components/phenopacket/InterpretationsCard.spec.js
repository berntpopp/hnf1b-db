import { describe, expect, it } from 'vitest';

import InterpretationsCard from '@/components/phenopacket/InterpretationsCard.vue';

const { methods } = InterpretationsCard;

describe('InterpretationsCard consequence from a c. notation', () => {
  it.each([
    ['NM_000458.4:c.544+1G>T', 'Splice Donor'],
    ['NM_000458.4:c.345-2A>G', 'Splice Acceptor'],
    ['NM_000458.4:c.544+40G>T', 'Intronic'],
    // The minus sign of a 5' UTR position is not an intronic offset.
    ['NM_000458.4:c.-2A>G', 'Coding'],
    ['NM_000458.4:c.494G>A', 'Coding'],
  ])('%s is %s', (value, expected) => {
    const descriptor = { expressions: [{ syntax: 'hgvs.c', value }] };
    expect(methods.getMolecularConsequenceFromDescriptor.call(methods, descriptor)).toBe(expected);
  });
});

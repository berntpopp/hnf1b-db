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

describe('InterpretationsCard classification', () => {
  it.each([
    // [acmgPathogenicityClassification, interpretationStatus, shown]
    ['LIKELY_PATHOGENIC', 'CAUSATIVE', 'Likely Path.'],
    ['BENIGN', 'PATHOGENIC', 'Benign'],
    ['NOT_PROVIDED', 'PATHOGENIC', 'Pathogenic'],
    [undefined, 'UNCERTAIN_SIGNIFICANCE', 'VUS'],
    ['NOT_PROVIDED', 'CAUSATIVE', 'Not provided'],
    [undefined, 'UNKNOWN_STATUS', 'Not provided'],
    [undefined, undefined, 'Not provided'],
  ])('%s with status %s is shown as %s', (acmg, status, expected) => {
    const interpretation = {
      diagnosis: {
        genomicInterpretations: [
          {
            interpretationStatus: status,
            variantInterpretation: { acmgPathogenicityClassification: acmg },
          },
        ],
      },
    };
    expect(methods.getStatusLabel(methods.getInterpretationStatus(interpretation))).toBe(expected);
  });
});

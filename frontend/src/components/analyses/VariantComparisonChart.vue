<template>
  <div class="variant-comparison-container" v-bind="ariaProps">
    <span :id="titleId" class="sr-only">{{ chartName }}</span>
    <span :id="descId" class="sr-only">{{ description }}</span>
    <ChartExportMenu
      :svg-el="svgEl"
      :rows="exportRows"
      :columns="exportColumns"
      :chart-name="chartName"
    />
    <div ref="chart" aria-hidden="true" />
    <details class="chart-data-table">
      <summary>View data as table</summary>
      <table>
        <thead>
          <tr>
            <th v-for="c in exportColumns" :key="c.key">{{ c.label }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(r, i) in exportRows" :key="i">
            <td v-for="c in exportColumns" :key="c.key">{{ r[c.key] }}</td>
          </tr>
        </tbody>
      </table>
    </details>
  </div>
</template>

<script>
import { ref, computed } from 'vue';
import * as d3 from 'd3';
import ChartExportMenu from '@/components/analyses/ChartExportMenu.vue';
import { useChartAccessibility } from '@/composables/useChartAccessibility';
import { renderLines, strong } from '@/utils/tooltip';

/**
 * Wording for the denominator of the percentages. It depends on the reporting
 * mode of the response, so it is never assumed.
 */
const DENOMINATORS = {
  reported_only: {
    axis: ['Prevalence among people', 'with the phenotype recorded (%)'],
    note: 'Percentages count only people for whom the phenotype was recorded as present or absent',
    total: 'with phenotype recorded',
    percent: '% present of recorded',
    tooltip: ' with the phenotype recorded',
  },
  all_cases: {
    axis: ['Prevalence among', 'all people in the group (%)'],
    note: 'Percentages count everybody in the group; a phenotype that was not recorded counts as absent',
    total: 'in group',
    percent: '% present of group',
    tooltip: ' in the group',
  },
};
const UNKNOWN_DENOMINATOR = {
  axis: ['Prevalence (%)'],
  note: '',
  total: 'total',
  percent: '%',
  tooltip: '',
};

export default {
  name: 'VariantComparisonChart',
  components: { ChartExportMenu },
  props: {
    comparisonData: {
      type: Object,
      default: () => null,
    },
    comparisonType: {
      type: String,
      default: 'truncating_vs_non_truncating',
    },
    organSystemFilter: {
      type: String,
      default: 'all',
    },
    width: {
      type: Number,
      default: 1200,
    },
    height: {
      type: Number,
      default: 600,
    },
    margin: {
      type: Object,
      default: () => ({ top: 120, right: 30, bottom: 220, left: 80 }),
    },
    chartName: { type: String, default: 'Variant group phenotype comparison' },
  },
  setup(props) {
    const svgEl = ref(null);

    const denominator = computed(
      () => DENOMINATORS[props.comparisonData?.metadata?.reporting_mode] ?? UNKNOWN_DENOMINATOR
    );

    const exportRows = computed(() => {
      const data = props.comparisonData;
      if (!data || !Array.isArray(data.phenotypes)) return [];
      return data.phenotypes.map((p) => ({
        phenotype: p.hpo_label,
        hpo_id: p.hpo_id ?? '',
        group1_present: p.group1_present,
        group1_total: p.group1_total,
        group1_percent:
          typeof p.group1_percentage === 'number' ? p.group1_percentage.toFixed(1) : '',
        group2_present: p.group2_present,
        group2_total: p.group2_total,
        group2_percent:
          typeof p.group2_percentage === 'number' ? p.group2_percentage.toFixed(1) : '',
        p_value: typeof p.p_value === 'number' ? p.p_value : '',
        p_value_fdr: typeof p.p_value_fdr === 'number' ? p.p_value_fdr : '',
        effect_size: typeof p.effect_size === 'number' ? p.effect_size.toFixed(2) : '',
        significant: p.significant ? 'yes' : 'no',
      }));
    });

    const exportColumns = computed(() => {
      const g1 = props.comparisonData?.group1_name ?? 'Group 1';
      const g2 = props.comparisonData?.group2_name ?? 'Group 2';
      const { total, percent } = denominator.value;
      return [
        { key: 'phenotype', label: 'Phenotype' },
        { key: 'hpo_id', label: 'HPO ID' },
        { key: 'group1_present', label: `${g1} present` },
        { key: 'group1_total', label: `${g1} ${total}` },
        { key: 'group1_percent', label: `${g1} ${percent}` },
        { key: 'group2_present', label: `${g2} present` },
        { key: 'group2_total', label: `${g2} ${total}` },
        { key: 'group2_percent', label: `${g2} ${percent}` },
        { key: 'p_value', label: 'p (Fisher)' },
        { key: 'p_value_fdr', label: 'p (FDR)' },
        { key: 'effect_size', label: "Cohen's h" },
        { key: 'significant', label: 'Significant' },
      ];
    });

    const summary = computed(() => {
      const data = props.comparisonData;
      if (!data || !Array.isArray(data.phenotypes) || !data.phenotypes.length) {
        return `${props.chartName}: no data.`;
      }
      const g1 = data.group1_name ?? 'Group 1';
      const g2 = data.group2_name ?? 'Group 2';
      const total1 = data.group1_count ?? '';
      const total2 = data.group2_count ?? '';
      const note = denominator.value.note ? `${denominator.value.note}. ` : '';
      const sig = data.phenotypes.filter((p) => p.significant);
      const sigText = sig.length
        ? `${sig.length} of ${data.phenotypes.length} phenotypes show significant differences (FDR p < 0.05): ${sig
            .slice(0, 5)
            .map((p) => p.hpo_label)
            .join(', ')}${sig.length > 5 ? ` and ${sig.length - 5} more` : ''}`
        : `No phenotypes reach FDR p < 0.05 across ${data.phenotypes.length} tested`;
      return `${props.chartName}. ${g1} (n=${total1}) vs ${g2} (n=${total2}). ${note}${sigText}.`;
    });

    const a11y = useChartAccessibility({ chartName: props.chartName, summary });
    return { svgEl, denominator, exportRows, exportColumns, ...a11y };
  },
  watch: {
    comparisonData: {
      handler() {
        this.renderChart();
      },
      deep: true,
    },
    organSystemFilter: {
      handler() {
        this.renderChart();
      },
    },
    // Re-render so axis ticks / labels stay legible when the responsive size changes.
    width() {
      this.renderChart();
    },
    height() {
      this.renderChart();
    },
  },
  mounted() {
    this.renderChart();
    window.addEventListener('resize', this.renderChart);
  },
  beforeUnmount() {
    window.removeEventListener('resize', this.renderChart);
    // Clean up tooltip appended to body
    d3.selectAll('.variant-comparison-tooltip').remove();
  },
  methods: {
    getShortLabels() {
      // Return short labels for bar groups based on comparison type
      // Use shorter labels when showing all organ systems to prevent overlap
      const isAllSystems = this.organSystemFilter === 'all';

      const labelMap = {
        truncating_vs_non_truncating: { group1: 'T', group2: 'nT' },
        truncating_vs_non_truncating_excl_cnv: { group1: 'T', group2: 'nT' },
        cnv_vs_point_mutation: isAllSystems
          ? { group1: 'C', group2: 'nC' }
          : { group1: 'CNV', group2: 'non-CNV' },
        cnv_deletion_vs_duplication: { group1: 'DEL', group2: 'DUP' },
      };
      return labelMap[this.comparisonType] || { group1: 'G1', group2: 'G2' };
    },
    getOrganSystemKeywords(system) {
      // Map organ systems to keyword patterns for flexible filtering
      // Uses general anatomical terms rather than exact phenotype names
      const keywordMap = {
        renal: ['renal', 'kidney', 'nephro', 'urinary', 'glomerular', 'chronic kidney disease'],
        metabolic: ['magnesemia', 'kalemia', 'uricemia', 'gout'],
        neurological: ['brain', 'neuro', 'behavioral', 'behaviour', 'seizure', 'cognitive'],
        pancreatic: ['pancrea', 'diabetes', 'mody', 'parathyroid', 'exocrine'],
      };
      return keywordMap[system] || [];
    },
    matchesOrganSystem(label, system) {
      // Check if a phenotype label matches keywords for an organ system
      const keywords = this.getOrganSystemKeywords(system);
      const lowerLabel = label.toLowerCase();
      return keywords.some((keyword) => lowerLabel.includes(keyword));
    },
    filterPhenotypesByOrganSystem(phenotypes, system) {
      if (system === 'all') return phenotypes;

      // Special handling for "other" - phenotypes that don't match any defined system
      if (system === 'other') {
        const systems = ['renal', 'metabolic', 'neurological', 'pancreatic'];
        return phenotypes.filter((p) => {
          // Include phenotype if it doesn't match ANY organ system
          return !systems.some((sys) => this.matchesOrganSystem(p.hpo_label, sys));
        });
      }

      return phenotypes.filter((p) => this.matchesOrganSystem(p.hpo_label, system));
    },
    filterUninformativePhenotypes(phenotypes) {
      // Remove CKD stage phenotypes - these are only reported for specific cases
      // and always have p=1 which is not informative for comparison
      const ckdStagePatterns = [
        'stage 1 chronic kidney disease',
        'stage 2 chronic kidney disease',
        'stage 3 chronic kidney disease',
        'stage 4 chronic kidney disease',
        'stage 5 chronic kidney disease',
        'chronic kidney disease, not specified',
      ];
      return phenotypes.filter((p) => {
        const lowerLabel = p.hpo_label.toLowerCase();
        return !ckdStagePatterns.some((pattern) => lowerLabel.includes(pattern));
      });
    },
    renderChart() {
      d3.select(this.$refs.chart).selectAll('*').remove();
      // Clean up any existing tooltips from previous renders
      d3.selectAll('.variant-comparison-tooltip').remove();

      if (
        !this.comparisonData ||
        !this.comparisonData.phenotypes ||
        this.comparisonData.phenotypes.length === 0
      ) {
        d3.select(this.$refs.chart)
          .append('div')
          .style('text-align', 'center')
          .style('padding', '40px')
          .style('opacity', 0.7)
          .text('No comparison data available');
        return;
      }

      const { width, height, margin } = this;
      const svgWidth = width - margin.left - margin.right;
      const svgHeight = height - margin.top - margin.bottom;

      // Render fluidly via CSS (width:100%; height:auto) so the SVG scales to
      // its container on mobile; the viewBox keeps the internal coordinates.
      const svgRoot = d3
        .select(this.$refs.chart)
        .append('svg')
        .attr('viewBox', `0 0 ${width} ${height}`)
        .attr('preserveAspectRatio', 'xMinYMin meet')
        .style('width', '100%')
        .style('height', 'auto')
        .style('max-width', `${width}px`);
      this.svgEl = typeof svgRoot.node === 'function' ? svgRoot.node() : null;
      const svg = svgRoot.append('g').attr('transform', `translate(${margin.left},${margin.top})`);

      // Apply filtering: first remove uninformative phenotypes, then filter by organ system
      const allPhenotypes = this.comparisonData.phenotypes;
      const informativePhenotypes = this.filterUninformativePhenotypes(allPhenotypes);
      const data = this.filterPhenotypesByOrganSystem(
        informativePhenotypes,
        this.organSystemFilter
      );

      // If no phenotypes match the filter, show a message
      if (data.length === 0) {
        d3.select(this.$refs.chart)
          .append('div')
          .style('text-align', 'center')
          .style('padding', '40px')
          .style('opacity', 0.7)
          .text(`No phenotypes found for ${this.organSystemFilter} organ system`);
        return;
      }

      const group1Name = this.comparisonData.group1_name;
      const group2Name = this.comparisonData.group2_name;

      // Tooltip div - positioned to the right of cursor to avoid cutoff
      const tooltip = d3
        .select('body')
        .append('div')
        .attr('class', 'variant-comparison-tooltip')
        .style('position', 'fixed')
        .style('background-color', 'rgb(var(--v-theme-surface))')
        .style('color', 'rgb(var(--v-theme-on-surface))')
        .style('border', '1px solid rgba(var(--v-theme-on-surface), 0.2)')
        .style('border-radius', '4px')
        .style('padding', '8px')
        .style('pointer-events', 'none')
        .style('opacity', 0)
        .style('font-size', '12px')
        .style('box-shadow', '0 2px 4px rgba(0,0,0,0.1)')
        .style('z-index', 10000)
        .style('max-width', '250px');

      const showTooltip = (event, d, group, status) => {
        const present = status === 'Present';
        const count = d[`${group}_${present ? 'present' : 'absent'}`];
        const percentage = present ? d[`${group}_percentage`] : 100 - d[`${group}_percentage`];
        renderLines(tooltip.node(), [
          [strong(this.comparisonData[`${group}_name`])],
          [strong(d.hpo_label)],
          ['Phenotype: ', strong(status)],
          ['Count: ', strong(count), ` / ${d[`${group}_total`]}${this.denominator.tooltip}`],
          ['Percentage: ', strong(`${percentage.toFixed(1)}%`)],
        ]);
        tooltip
          .style('left', event.clientX + 15 + 'px')
          .style('top', event.clientY - 10 + 'px')
          .transition()
          .duration(200)
          .style('opacity', 0.95);
      };

      // Color scale for yes/no only
      const colorYes = '#FF9800'; // Orange for phenotype present
      const colorNo = '#1976D2'; // Dark blue for phenotype absent

      // X scale for phenotypes (categorical) - now horizontal axis
      const x = d3
        .scaleBand()
        .domain(data.map((d) => d.hpo_label))
        .range([0, svgWidth])
        .padding(0.1);

      // Y scale for percentages (0-100) - now vertical axis
      const y = d3.scaleLinear().domain([0, 100]).range([svgHeight, 0]);

      // Width of each bar group
      const barGroupWidth = x.bandwidth();
      const barWidth = barGroupWidth / 2; // Two bars per phenotype (T and nT)

      // Draw bars for each phenotype
      data.forEach((d) => {
        const xPos = x(d.hpo_label);

        // Group 1 (e.g., Truncating) - "Yes" segment (bottom, stacked first)
        svg
          .append('rect')
          .attr('class', 'bar-group1-yes')
          .attr('x', xPos)
          .attr('y', y(d.group1_percentage))
          .attr('width', barWidth - 2)
          .attr('height', svgHeight - y(d.group1_percentage))
          .attr('fill', colorYes)
          .attr('opacity', 0.9)
          .on('mouseover', (event) => {
            showTooltip(event, d, 'group1', 'Present');
          })
          .on('mouseout', () => {
            tooltip.transition().duration(200).style('opacity', 0);
          });

        // Group 1 - "No" segment (on top of yes segment)
        svg
          .append('rect')
          .attr('class', 'bar-group1-no')
          .attr('x', xPos)
          .attr('y', y(100))
          .attr('width', barWidth - 2)
          .attr('height', y(d.group1_percentage) - y(100))
          .attr('fill', colorNo)
          .attr('opacity', 0.9)
          .on('mouseover', (event) => {
            showTooltip(event, d, 'group1', 'Absent');
          })
          .on('mouseout', () => {
            tooltip.transition().duration(200).style('opacity', 0);
          });

        // Group 2 (e.g., Non-truncating) - "Yes" segment
        svg
          .append('rect')
          .attr('class', 'bar-group2-yes')
          .attr('x', xPos + barWidth + 2)
          .attr('y', y(d.group2_percentage))
          .attr('width', barWidth - 2)
          .attr('height', svgHeight - y(d.group2_percentage))
          .attr('fill', colorYes)
          .attr('opacity', 0.9)
          .on('mouseover', (event) => {
            showTooltip(event, d, 'group2', 'Present');
          })
          .on('mouseout', () => {
            tooltip.transition().duration(200).style('opacity', 0);
          });

        // Group 2 - "No" segment
        svg
          .append('rect')
          .attr('class', 'bar-group2-no')
          .attr('x', xPos + barWidth + 2)
          .attr('y', y(100))
          .attr('width', barWidth - 2)
          .attr('height', y(d.group2_percentage) - y(100))
          .attr('fill', colorNo)
          .attr('opacity', 0.9)
          .on('mouseover', (event) => {
            showTooltip(event, d, 'group2', 'Absent');
          })
          .on('mouseout', () => {
            tooltip.transition().duration(200).style('opacity', 0);
          });

        // Add group labels below each bar pair
        const shortLabels = this.getShortLabels();
        svg
          .append('text')
          .attr('x', xPos + barWidth / 2)
          .attr('y', svgHeight + 20)
          .attr('text-anchor', 'middle')
          .attr('font-size', '12px')
          .attr('font-weight', 'bold')
          .text(shortLabels.group1);

        svg
          .append('text')
          .attr('x', xPos + barWidth + 2 + barWidth / 2)
          .attr('y', svgHeight + 20)
          .attr('text-anchor', 'middle')
          .attr('font-size', '12px')
          .attr('font-weight', 'bold')
          .text(shortLabels.group2);

        // Add count labels inside bars if there's enough space
        // Group 1 "yes" label
        if (d.group1_percentage > 15) {
          svg
            .append('text')
            .attr('x', xPos + barWidth / 2)
            .attr('y', y(d.group1_percentage / 2))
            .attr('text-anchor', 'middle')
            .attr('dy', '.35em')
            .attr('font-size', '11px')
            .attr('font-weight', 'bold')
            .attr('fill', 'white')
            .text(`${d.group1_present}`)
            .style('pointer-events', 'none');
        }

        // Group 2 "yes" label
        if (d.group2_percentage > 15) {
          svg
            .append('text')
            .attr('x', xPos + barWidth + 2 + barWidth / 2)
            .attr('y', y(d.group2_percentage / 2))
            .attr('text-anchor', 'middle')
            .attr('dy', '.35em')
            .attr('font-size', '11px')
            .attr('font-weight', 'bold')
            .attr('fill', 'white')
            .text(`${d.group2_present}`)
            .style('pointer-events', 'none');
        }
      });

      // Add p-value and effect size annotations above each bar pair
      // Adapt display based on number of phenotypes
      const showAllAnnotations = data.length <= 15;
      const showDiagonal = data.length > 10; // Use diagonal layout when many phenotypes

      data.forEach((d) => {
        const xPos = x(d.hpo_label);
        const centerX = xPos + barGroupWidth / 2;

        // Only show p-value annotations for significant results when many phenotypes
        // or all annotations when few phenotypes
        if (!showAllAnnotations && !d.significant) return;

        // P-value text - use FDR-corrected p-value for display (matches R script)
        // The significance labeling uses qfdr (FDR-adjusted) not raw pfisher
        const pFdr = d.p_value_fdr;
        let pValueText;
        if (pFdr === null || pFdr === undefined) {
          pValueText = 'N/A';
        } else if (pFdr < 0.001) {
          pValueText = showDiagonal ? '***' : 'p<0.001***';
        } else if (pFdr < 0.01) {
          pValueText = showDiagonal ? '**' : `p=${pFdr.toFixed(3)}**`;
        } else if (pFdr < 0.05) {
          pValueText = showDiagonal ? '*' : `p=${pFdr.toFixed(3)}*`;
        } else {
          pValueText = showDiagonal ? '' : `p=${pFdr.toFixed(3)}`;
        }

        // Skip non-significant results in diagonal mode (no label to show)
        if (showDiagonal && pValueText === '') return;

        if (showDiagonal) {
          // Diagonal layout for many phenotypes - larger font, positioned above bars
          svg
            .append('text')
            .attr('x', centerX)
            .attr('y', -10)
            .attr('text-anchor', 'middle')
            .attr('font-size', '16px')
            .attr('fill', '#D32F2F')
            .attr('font-weight', 'bold')
            .text(pValueText);
        } else {
          // Horizontal layout for few phenotypes
          svg
            .append('text')
            .attr('x', centerX)
            .attr('y', -20)
            .attr('text-anchor', 'middle')
            .attr('font-size', '10px')
            .attr('fill', d.significant ? '#D32F2F' : 'currentColor')
            .attr('font-weight', d.significant ? 'bold' : 'normal')
            .text(pValueText);

          // Effect size (Cohen's h) - only show when few phenotypes
          if (d.effect_size !== null) {
            const h = d.effect_size;
            const label = h < 0.2 ? 'small' : h < 0.5 ? 'medium' : 'large';
            svg
              .append('text')
              .attr('x', centerX)
              .attr('y', -8)
              .attr('text-anchor', 'middle')
              .attr('font-size', '9px')
              .attr('fill', 'currentColor')
              .attr('fill-opacity', 0.7)
              .text(`h=${h.toFixed(2)} (${label})`);
          }
        }
      });

      // X axis (phenotype labels)
      const xAxis = svg
        .append('g')
        .attr('transform', `translate(0,${svgHeight + 35})`)
        .call(d3.axisBottom(x).tickSize(0));

      xAxis
        .selectAll('text')
        .style('font-size', '12px')
        .style('text-anchor', 'end')
        .attr('transform', 'rotate(-45)')
        .attr('dx', '-0.5em')
        .attr('dy', '0.5em');

      // Y axis (percentage)
      svg
        .append('g')
        .call(
          d3
            .axisLeft(y)
            .ticks(10)
            .tickFormat((d) => `${d}%`)
        )
        .selectAll('text')
        .style('font-size', '12px');

      // Title
      svg
        .append('text')
        .attr('x', svgWidth / 2)
        .attr('y', -100)
        .attr('text-anchor', 'middle')
        .style('font-size', '20px')
        .style('font-weight', 'bold')
        .text(`${group1Name} vs ${group2Name} - Phenotype Prevalence Comparison`);

      // Subtitle with group sizes
      svg
        .append('text')
        .attr('x', svgWidth / 2)
        .attr('y', -82)
        .attr('text-anchor', 'middle')
        .style('font-size', '14px')
        .style('fill', 'currentColor')
        .style('fill-opacity', 0.7)
        .text(
          `${group1Name}: n=${this.comparisonData.group1_count} | ${group2Name}: n=${this.comparisonData.group2_count}`
        );

      // What the percentages refer to
      svg
        .append('text')
        .attr('class', 'denominator-note')
        .attr('x', svgWidth / 2)
        .attr('y', -65)
        .attr('text-anchor', 'middle')
        .style('font-size', '12px')
        .style('fill', 'currentColor')
        .style('fill-opacity', 0.7)
        .text(this.denominator.note);

      // Y-axis label, one element per line; the last one is next to the axis
      const axisLines = this.denominator.axis;
      axisLines.forEach((line, index) => {
        svg
          .append('text')
          .attr('class', 'y-axis-label')
          .attr('transform', 'rotate(-90)')
          .attr('x', -svgHeight / 2)
          .attr('y', -48 - 16 * (axisLines.length - 1 - index))
          .attr('text-anchor', 'middle')
          .style('font-size', '13px')
          .style('font-weight', 'bold')
          .text(line);
      });

      // Legend - two-row layout above the chart (below subtitle)
      const legend = svg.append('g').attr('transform', `translate(${svgWidth / 2 - 150}, -50)`);

      const shortLabels = this.getShortLabels();

      // Row 1: Present/Absent indicators (centered)
      legend
        .append('rect')
        .attr('x', 0)
        .attr('y', 0)
        .attr('width', 14)
        .attr('height', 14)
        .attr('fill', colorYes);
      legend.append('text').attr('x', 18).attr('y', 11).style('font-size', '12px').text('Present');

      legend
        .append('rect')
        .attr('x', 100)
        .attr('y', 0)
        .attr('width', 14)
        .attr('height', 14)
        .attr('fill', colorNo);
      legend.append('text').attr('x', 118).attr('y', 11).style('font-size', '12px').text('Absent');

      // Row 2: Bar label explanations (on separate line to avoid overlap)
      legend
        .append('text')
        .attr('x', 200)
        .attr('y', 11)
        .style('font-size', '11px')
        .style('fill', 'currentColor')
        .style('fill-opacity', 0.7)
        .text(`${shortLabels.group1} = ${group1Name}  |  ${shortLabels.group2} = ${group2Name}`);
    },
  },
};
</script>

<style scoped>
.variant-comparison-container {
  width: 100%;
  overflow-x: auto;
  position: relative;
}

.chart-data-table {
  margin-top: 16px;
  font-size: 14px;
}
.chart-data-table summary {
  cursor: pointer;
  padding: 4px 0;
  color: rgb(var(--v-theme-on-surface), 0.7);
}
.chart-data-table table {
  width: 100%;
  border-collapse: collapse;
  margin-top: 8px;
}
.chart-data-table th,
.chart-data-table td {
  padding: 4px 8px;
  border: 1px solid rgb(var(--v-theme-on-surface), 0.12);
  text-align: left;
}
</style>

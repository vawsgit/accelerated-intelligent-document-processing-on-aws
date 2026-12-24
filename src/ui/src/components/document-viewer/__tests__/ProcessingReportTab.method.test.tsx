// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0

/**
 * The Extraction Outcome panel names what extracted the section: the accelerator's own
 * single pass, its agentic extraction, or an external agent.
 */

import { render, screen } from '@testing-library/react';
import React from 'react';
import { IntlProvider } from 'react-intl';
import { describe, expect, it } from 'vitest';

import ProcessingReportTab from '../ProcessingReportTab';

const English = ({ children }: { children: React.ReactNode }) => (
  <IntlProvider locale="en" defaultLocale="en">
    {children}
  </IntlProvider>
);

/** The value of the outcome cell with this label. */
const cell = (label: string): string | null | undefined => screen.getByText(label).nextElementSibling?.textContent;

describe('Extraction Outcome', () => {
  it.each([
    ['traditional', 'us.amazon.nova-pro-v1:0', 'Standard extraction · 4.0s', 'Standard', 'Model'],
    ['agentic', 'us.anthropic.claude-sonnet-5', 'Agentic extraction · 4.0s', 'Agentic', 'Model'],
    ['external', 'GENAIIDP_invoices/v1', 'External agent extraction · 4.0s', 'External agent', 'Agent'],
  ])('names the %s method and what did the work', (method, model, heading, value, label) => {
    render(<ProcessingReportTab metadata={{ extraction_method: method, extraction_model: model, extraction_time_seconds: 4 }} />, {
      wrapper: English,
    });

    expect(screen.getByText(heading)).toBeTruthy();
    expect(cell('Method')).toBe(value);
    expect(cell(label)).toBe(model);
  });

  it('names an external agent when the extraction time is unknown', () => {
    render(<ProcessingReportTab metadata={{ extraction_method: 'external' }} />, { wrapper: English });

    expect(screen.getByText('External agent extraction')).toBeTruthy();
  });
});

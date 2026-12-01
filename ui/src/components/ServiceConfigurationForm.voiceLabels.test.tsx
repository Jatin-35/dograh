import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeAll, describe, expect, it, vi } from 'vitest';

import {
    type ProviderSchema,
    type ServiceConfigurationDefaults,
    ServiceConfigurationForm,
} from './ServiceConfigurationForm';

vi.mock('@/context/UserConfigContext', () => ({ useUserConfig: () => ({ userConfig: null }) }));
vi.mock('@/client/sdk.gen', () => ({ getDefaultConfigurationsApiV1UserConfigurationsDefaultsGet: vi.fn() }));
vi.mock('@/components/VoiceSelector', () => ({ VoiceSelector: () => null }));

beforeAll(() => {
    globalThis.ResizeObserver ??= class {
        observe() {}
        unobserve() {}
        disconnect() {}
    };
    Element.prototype.hasPointerCapture ??= () => false;
    Element.prototype.releasePointerCapture ??= () => {};
    Element.prototype.scrollIntoView ??= () => {};
});

// A cut-down VartalaapTTSConfiguration: the voice field as the backend sends
// it, with a label per voice id.
const VARTALOOP = {
    description: 'Vartaloop',
    properties: {
        provider: { const: 'vartalaap', default: 'vartalaap', title: 'Provider', type: 'string' },
        api_key: { title: 'Api Key', type: 'string' },
        voice: {
            type: 'string',
            title: 'Voice',
            default: 'saanvi',
            allow_custom_input: true,
            examples: ['saanvi', 'anagha', 'x_becca'],
            option_labels: {
                saanvi: 'Saanvi · Hinglish · Female',
                anagha: 'Anagha · Marathi · Female',
                x_becca: 'Becca · English (US) Expressive · Female',
            },
        },
        audio_format: { type: 'string', title: 'Audio Format', default: 'pcm16', enum: ['pcm16', 'mulaw', 'alaw'] },
    },
    required: ['api_key'],
    type: 'object',
};

const DEFAULTS = {
    llm: {},
    tts: { vartalaap: VARTALOOP } as unknown as Record<string, ProviderSchema>,
    stt: {},
    embeddings: {},
    realtime: {},
    default_providers: { tts: 'vartalaap' },
} as ServiceConfigurationDefaults;

function renderVoiceTab() {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(
        <ServiceConfigurationForm
            mode="global"
            onSave={onSave}
            configurationDefaults={DEFAULTS}
            initialConfig={{ tts: { provider: 'vartalaap', voice: 'saanvi', api_key: 'k' } }}
            forceRealtime={false}
        />,
    );
    fireEvent.mouseDown(screen.getByRole('tab', { name: 'Voice' }));
    fireEvent.click(screen.getByRole('tab', { name: 'Voice' }));
    return onSave;
}

describe('voice dropdown labels', () => {
    it('shows each voice with its language and gender, and saves the plain id', async () => {
        const onSave = renderVoiceTab();
        await screen.findAllByRole('combobox');
        const trigger = document.getElementById('tts_voice') as HTMLElement;
        expect(trigger.textContent).toContain('Saanvi · Hinglish · Female');

        fireEvent.keyDown(trigger, { key: 'ArrowDown' });
        expect(await screen.findByRole('option', { name: 'Anagha · Marathi · Female' })).toBeTruthy();
        const becca = await screen.findByRole('option', { name: 'Becca · English (US) Expressive · Female' });
        fireEvent.keyDown(becca, { key: 'Enter' });

        fireEvent.click(screen.getByRole('button', { name: 'Save Configuration' }));
        await waitFor(() => expect(onSave).toHaveBeenCalled());
        expect(onSave.mock.calls[0][0].tts).toMatchObject({ provider: 'vartalaap', voice: 'x_becca' });
    });
});

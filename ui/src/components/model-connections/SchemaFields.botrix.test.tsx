// BotrixAI form features carried into the v1.49 model-connections form:
// field labels, fields shown only for other fields' values, titled sections,
// Vartaloop's language/gender voice labels and Inworld Realtime's own STT/TTS.
import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { cleanSettings, realtimeCustomRoles } from "./configuration";
import { SchemaFields } from "./SchemaFields";
import { selectOption, selectOptions } from "./test-helpers";
import type { ConfigurationSpec, FieldSchema } from "./types";

function Editor({ schema, initial, onSave = vi.fn() }: { schema: FieldSchema; initial: Record<string, unknown>; onSave?: (values: Record<string, unknown>) => void }) {
    const [values, setValues] = useState(initial);
    return <form onSubmit={event => { event.preventDefault(); onSave(cleanSettings(values, schema)); }}>
        <SchemaFields schema={schema} values={values} onChange={(name, value) => setValues(previous => ({ ...previous, [name]: value }))} />
        <button type="submit">Save</button>
    </form>;
}

describe("field labels", () => {
    it("shows a field's label instead of its generated title", () => {
        render(<Editor schema={{ properties: { stt_source: { type: "string", title: "Stt Source", label: "Transcriber", enum: ["inworld", "custom"] } } }} initial={{}} />);
        expect(screen.getByText("Transcriber")).toBeTruthy();
        expect(screen.queryByText("Stt Source")).toBeNull();
    });
});

describe("fields shown only for other fields' values", () => {
    const schema: FieldSchema = { properties: {
        stt_source: { type: "string", title: "Transcriber", enum: ["inworld", "custom"], default: "inworld" },
        stt_model: { type: "string", title: "Transcription model", examples: ["inworld/inworld-stt-1"], visible_when: { stt_source: "inworld" } },
    } };

    it("hides the field when the other field changes, and leaves it out of the save", () => {
        const onSave = vi.fn();
        render(<Editor schema={schema} initial={{ stt_source: "inworld", stt_model: "inworld/inworld-stt-1" }} onSave={onSave} />);
        expect(screen.getByText("Transcription model")).toBeTruthy();
        selectOption("Transcriber", "custom");
        expect(screen.queryByText("Transcription model")).toBeNull();
        fireEvent.click(screen.getByRole("button", { name: "Save" }));
        expect(onSave).toHaveBeenLastCalledWith(expect.objectContaining({ stt_source: "custom" }));
    });
});

describe("a provider whose fields name sections", () => {
    it("shows one titled box per section, in the declared order", () => {
        render(<Editor initial={{}} schema={{
            sections: ["Transcriber", "LLM", "Voice"],
            properties: {
                voice: { type: "string", title: "Voice", section: "Voice" },
                model: { type: "string", title: "Model", section: "LLM" },
                stt_model: { type: "string", title: "Transcription model", section: "Transcriber" },
            },
        }} />);
        const boxes = screen.getAllByRole("group");
        expect(boxes.map(box => box.querySelector("legend")?.textContent)).toEqual(["Transcriber", "LLM", "Voice"]);
        expect(within(boxes[1]).getByText("Model")).toBeTruthy();
    });
});

describe("Vartaloop voice labels", () => {
    it("lists each voice with its language and gender and saves the plain id", () => {
        const onSave = vi.fn();
        render(<Editor onSave={onSave} initial={{ voice: "saanvi" }} schema={{ properties: { voice: {
            type: "string", title: "Voice", allow_custom_input: true,
            examples: ["saanvi", "anagha", "x_becca"],
            option_labels: {
                saanvi: "Saanvi · Hinglish · Female",
                anagha: "Anagha · Marathi · Female",
                x_becca: "Becca · English (US) Expressive · Female",
            },
        } } }} />);
        expect(selectOptions("Voice")).toEqual([
            "Saanvi · Hinglish · Female", "Anagha · Marathi · Female", "Becca · English (US) Expressive · Female",
        ]);
        selectOption("Voice", "Becca · English (US) Expressive · Female");
        fireEvent.click(screen.getByRole("button", { name: "Save" }));
        expect(onSave).toHaveBeenLastCalledWith({ voice: "x_becca" });
    });
});

describe("Inworld Realtime with its own transcriber and/or voice", () => {
    const realtime = (settings: Record<string, unknown>): ConfigurationSpec => ({
        version: 3, mode: "realtime",
        llm: { provider_connection_uuid: "llm", settings: {} },
        realtime: { provider_connection_uuid: "inworld", settings },
    });

    it("adds STT and/or TTS only for the custom sources", () => {
        expect(realtimeCustomRoles(realtime({}))).toEqual([]);
        expect(realtimeCustomRoles(realtime({ stt_source: "custom" }))).toEqual(["stt"]);
        expect(realtimeCustomRoles(realtime({ tts_source: "custom" }))).toEqual(["tts"]);
        expect(realtimeCustomRoles(realtime({ stt_source: "custom", tts_source: "custom" }))).toEqual(["stt", "tts"]);
        expect(realtimeCustomRoles(realtime({ stt_tts_source: "dograh" }))).toEqual(["stt", "tts"]);
    });

    it("never adds them to a pipeline configuration", () => {
        expect(realtimeCustomRoles({ ...realtime({ stt_source: "custom" }), mode: "pipeline" })).toEqual([]);
    });
});

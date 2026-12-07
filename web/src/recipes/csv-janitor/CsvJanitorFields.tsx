import { useEffect, useRef, useState, type ReactElement } from "react";

import { Field } from "../../components/a11y/Field";
import { FieldGroup, fieldGroupDescriptionId } from "../../components/a11y/FieldGroup";
import { Button } from "../../components/ui/Button";
import { TEXT } from "../../text";
import type { RecipeFieldsProps } from "../types";
import { useDraftLocaleSync } from "../useDraftLocaleSync";
import {
  addButtonId,
  CASE_MODES,
  DELIMITERS,
  ENCODINGS,
  FILTER_OPS,
  FORMULA_GUARDS,
  hasDeduplicateColumns,
  parseCsvJanitor,
  rowFieldId,
  singleFieldId,
  SORT_DIRECTIONS,
  type CaseRuleRow,
  type CsvJanitorFormValues,
  type FilterRow,
  type RenameColumnRow,
  type SortKeyRow,
} from "./schema";
import type { CsvJanitorSettings } from "./settings";

const T = TEXT.csvJanitor;

type ColumnListField =
  "trim_columns" | "collapse_whitespace_columns" | "deduplicate_by" | "output_columns";
type OptionField = "input_delimiter" | "input_encoding" | "output_delimiter" | "formula_guard";

interface OptionSelect<F extends OptionField> {
  readonly field: F;
  readonly label: string;
  readonly hint?: string;
  readonly options: readonly CsvJanitorFormValues[F][];
  readonly labels: Readonly<Record<CsvJanitorFormValues[F], string>>;
}

function columnListsBeforeDedup(): readonly {
  field: Extract<
    ColumnListField,
    "trim_columns" | "collapse_whitespace_columns" | "deduplicate_by"
  >;
  label: string;
  hint: string;
}[] {
  return [
    { field: "trim_columns", label: T.trimColumns, hint: T.trimColumnsHint },
    { field: "collapse_whitespace_columns", label: T.collapseColumns, hint: T.collapseColumnsHint },
    { field: "deduplicate_by", label: T.deduplicateBy, hint: T.deduplicateByHint },
  ];
}

/**
 * Formulário da CSV Janitor v3, escrito à mão (2.2; ADR 077), com defaults e limites do catálogo.
 * Guarda os próprios valores e entrega à Bancada, a cada mudança, o comando validado ou os erros.
 * Adicionar uma linha leva o foco a ela; remover devolve o foco ao botão de adicionar.
 */
export function CsvJanitorFields({
  settings,
  errors,
  onDraftChange,
}: RecipeFieldsProps<"csv-janitor", CsvJanitorSettings>): ReactElement {
  const [values, setValues] = useState(settings.defaults);
  const { limits } = settings;
  const pendingFocus = useRef<string | null>(null);
  const dedupEnabled = hasDeduplicateColumns(values);
  useDraftLocaleSync(() => {
    onDraftChange(parseCsvJanitor(values, limits));
  });

  useEffect(() => {
    if (pendingFocus.current !== null) {
      document.getElementById(pendingFocus.current)?.focus();
      pendingFocus.current = null;
    }
  });

  const update = (next: CsvJanitorFormValues, focusId: string | null = null): void => {
    pendingFocus.current = focusId;
    setValues(next);
    onDraftChange(parseCsvJanitor(next, limits));
  };

  const errorOf = (id: string): string | null => errors.get(id) ?? null;

  const optionSelect = <F extends OptionField>({
    field,
    label,
    hint,
    options,
    labels,
  }: OptionSelect<F>): ReactElement => (
    <Field
      id={singleFieldId(field)}
      label={label}
      {...(hint === undefined ? {} : { description: hint })}
      error={errorOf(singleFieldId(field))}
    >
      {(control) => (
        <select
          {...control}
          value={values[field]}
          onChange={(event) => {
            const chosen = options.find((option) => option === event.currentTarget.value);
            if (chosen !== undefined) {
              update({ ...values, [field]: chosen });
            }
          }}
        >
          {options.map((option) => (
            <option key={option} value={option}>
              {labels[option]}
            </option>
          ))}
        </select>
      )}
    </Field>
  );

  return (
    <>
      {optionSelect({
        field: "input_delimiter",
        label: T.inputDelimiter,
        options: DELIMITERS,
        labels: T.delimiters,
      })}
      {optionSelect({
        field: "input_encoding",
        label: T.inputEncoding,
        hint: T.inputEncodingHint,
        options: ENCODINGS,
        labels: T.inputEncodings,
      })}
      {optionSelect({
        field: "output_delimiter",
        label: T.outputDelimiter,
        options: DELIMITERS,
        labels: T.delimiters,
      })}
      <Field
        layout="inline"
        id={singleFieldId("output_bom")}
        label={T.outputBom}
        description={T.outputBomHint}
        error={errorOf(singleFieldId("output_bom"))}
      >
        {(control) => (
          <input
            {...control}
            type="checkbox"
            checked={values.output_bom}
            onChange={(event) => {
              update({ ...values, output_bom: event.currentTarget.checked });
            }}
          />
        )}
      </Field>
      {columnListsBeforeDedup().map(({ field, label, hint }) => (
        <Field
          key={field}
          id={singleFieldId(field)}
          label={label}
          description={`${hint} ${T.columnListHint}`}
          error={errorOf(singleFieldId(field))}
        >
          {(control) => (
            <textarea
              {...control}
              value={values[field]}
              onChange={(event) => {
                update({ ...values, [field]: event.currentTarget.value });
              }}
            />
          )}
        </Field>
      ))}
      <Field
        layout="inline"
        id={singleFieldId("deduplicate_normalized")}
        label={T.deduplicateNormalized}
        description={
          dedupEnabled
            ? T.deduplicateNormalizedHint
            : `${T.deduplicateNormalizedHint} ${T.deduplicateNormalizedDisabledHint}`
        }
        error={errorOf(singleFieldId("deduplicate_normalized"))}
      >
        {(control) => (
          <input
            {...control}
            type="checkbox"
            disabled={!dedupEnabled}
            checked={dedupEnabled ? values.deduplicate_normalized : false}
            onChange={(event) => {
              update({ ...values, deduplicate_normalized: event.currentTarget.checked });
            }}
          />
        )}
      </Field>
      <Field
        id={singleFieldId("output_columns")}
        label={T.outputColumns}
        description={`${T.outputColumnsHint} ${T.columnListHint}`}
        error={errorOf(singleFieldId("output_columns"))}
      >
        {(control) => (
          <textarea
            {...control}
            value={values.output_columns}
            onChange={(event) => {
              update({ ...values, output_columns: event.currentTarget.value });
            }}
          />
        )}
      </Field>
      <Field
        layout="inline"
        id={singleFieldId("drop_empty_columns")}
        label={T.dropEmptyColumns}
        description={T.dropEmptyColumnsHint}
        error={errorOf(singleFieldId("drop_empty_columns"))}
      >
        {(control) => (
          <input
            {...control}
            type="checkbox"
            checked={values.drop_empty_columns}
            onChange={(event) => {
              update({ ...values, drop_empty_columns: event.currentTarget.checked });
            }}
          />
        )}
      </Field>
      <Field
        layout="inline"
        id={singleFieldId("fill_short_rows")}
        label={T.fillShortRows}
        description={T.fillShortRowsHint}
        error={errorOf(singleFieldId("fill_short_rows"))}
      >
        {(control) => (
          <input
            {...control}
            type="checkbox"
            checked={values.fill_short_rows}
            onChange={(event) => {
              update({ ...values, fill_short_rows: event.currentTarget.checked });
            }}
          />
        )}
      </Field>
      <CaseRules
        rows={values.case_rules}
        max={limits.maxColumns}
        errorOf={errorOf}
        onChange={(case_rules, focusId) => {
          update({ ...values, case_rules }, focusId);
        }}
      />
      <Filters
        rows={values.filters}
        max={limits.maxFilters}
        errorOf={errorOf}
        onChange={(filters, focusId) => {
          update({ ...values, filters }, focusId);
        }}
      />
      <SortKeys
        rows={values.sort_by}
        max={limits.maxSortKeys}
        errorOf={errorOf}
        onChange={(sort_by, focusId) => {
          update({ ...values, sort_by }, focusId);
        }}
      />
      <RenameColumns
        rows={values.rename_columns}
        max={limits.maxColumns}
        errorOf={errorOf}
        onChange={(rename_columns, focusId) => {
          update({ ...values, rename_columns }, focusId);
        }}
      />
      {optionSelect({
        field: "formula_guard",
        label: T.formulaGuard,
        options: FORMULA_GUARDS,
        labels: T.formulaGuards,
      })}
    </>
  );
}

interface RowsProps<Row> {
  readonly rows: readonly Row[];
  readonly max: number;
  readonly errorOf: (id: string) => string | null;
  readonly onChange: (rows: readonly Row[], focusId: string | null) => void;
}

function CaseRules({ rows, max, errorOf, onChange }: RowsProps<CaseRuleRow>): ReactElement {
  const list = useRowList("case_rules", { rows, onChange, max });
  return (
    <FieldGroup
      id="csv-janitor-case_rules"
      legend={T.caseRules}
      description={T.caseRulesHint}
      error={errorOf(addButtonId("case_rules"))}
    >
      <ol className={ROW_LIST}>
        {rows.map((row, index) => (
          <li key={row.key} className={ROW_ITEM}>
            <ColumnInput
              id={rowFieldId("case_rules", index, "column")}
              row={index + 1}
              value={row.column}
              error={errorOf(rowFieldId("case_rules", index, "column"))}
              onChange={(column) => {
                list.replace(index, { ...row, column });
              }}
            />
            <Field
              id={rowFieldId("case_rules", index, "mode")}
              label={T.mode(index + 1)}
              error={errorOf(rowFieldId("case_rules", index, "mode"))}
            >
              {(control) => (
                <select
                  {...control}
                  value={row.mode}
                  onChange={(event) => {
                    list.replace(index, { ...row, mode: modeFrom(event.currentTarget.value) });
                  }}
                >
                  {CASE_MODES.map((mode) => (
                    <option key={mode} value={mode}>
                      {T.caseModes[mode]}
                    </option>
                  ))}
                </select>
              )}
            </Field>
            <RemoveRowButton
              groupLabel={T.caseRules}
              row={index + 1}
              onRemove={() => {
                list.remove(index);
              }}
            />
          </li>
        ))}
      </ol>
      <AddRowButton
        id={addButtonId("case_rules")}
        groupId="csv-janitor-case_rules"
        full={list.full}
        onAdd={() => {
          list.add({ key: crypto.randomUUID(), column: "", mode: "lower" }, "column");
        }}
      >
        {T.addCaseRule}
      </AddRowButton>
    </FieldGroup>
  );
}

function Filters({ rows, max, errorOf, onChange }: RowsProps<FilterRow>): ReactElement {
  const list = useRowList("filters", { rows, onChange, max });
  return (
    <FieldGroup
      id="csv-janitor-filters"
      legend={T.filters}
      description={T.filtersHint}
      error={errorOf(addButtonId("filters"))}
    >
      <ol className={ROW_LIST}>
        {rows.map((row, index) => (
          <li key={row.key} className={ROW_ITEM}>
            <ColumnInput
              id={rowFieldId("filters", index, "column")}
              row={index + 1}
              value={row.column}
              error={errorOf(rowFieldId("filters", index, "column"))}
              onChange={(column) => {
                list.replace(index, { ...row, column });
              }}
            />
            <Field
              id={rowFieldId("filters", index, "op")}
              label={T.op(index + 1)}
              error={errorOf(rowFieldId("filters", index, "op"))}
            >
              {(control) => (
                <select
                  {...control}
                  value={row.op}
                  onChange={(event) => {
                    list.replace(index, { ...row, op: opFrom(event.currentTarget.value) });
                  }}
                >
                  {FILTER_OPS.map((op) => (
                    <option key={op} value={op}>
                      {T.filterOps[op]}
                    </option>
                  ))}
                </select>
              )}
            </Field>
            {row.op !== "is_empty" && (
              <Field
                id={rowFieldId("filters", index, "value")}
                label={T.value(index + 1)}
                error={errorOf(rowFieldId("filters", index, "value"))}
              >
                {(control) => (
                  <input
                    {...control}
                    value={row.value}
                    onChange={(event) => {
                      list.replace(index, { ...row, value: event.currentTarget.value });
                    }}
                  />
                )}
              </Field>
            )}
            <RemoveRowButton
              groupLabel={T.filters}
              row={index + 1}
              onRemove={() => {
                list.remove(index);
              }}
            />
          </li>
        ))}
      </ol>
      <AddRowButton
        id={addButtonId("filters")}
        groupId="csv-janitor-filters"
        full={list.full}
        onAdd={() => {
          list.add({ key: crypto.randomUUID(), column: "", op: "eq", value: "" }, "column");
        }}
      >
        {T.addFilter}
      </AddRowButton>
    </FieldGroup>
  );
}

function SortKeys({ rows, max, errorOf, onChange }: RowsProps<SortKeyRow>): ReactElement {
  const list = useRowList("sort_by", { rows, onChange, max });
  return (
    <FieldGroup
      id="csv-janitor-sort_by"
      legend={T.sortBy}
      description={T.sortByHint(max)}
      error={errorOf(addButtonId("sort_by"))}
    >
      <ol className={ROW_LIST}>
        {rows.map((row, index) => (
          <li key={row.key} className={ROW_ITEM}>
            <ColumnInput
              id={rowFieldId("sort_by", index, "column")}
              row={index + 1}
              value={row.column}
              error={errorOf(rowFieldId("sort_by", index, "column"))}
              onChange={(column) => {
                list.replace(index, { ...row, column });
              }}
            />
            <Field
              id={rowFieldId("sort_by", index, "direction")}
              label={T.sortDirection(index + 1)}
              error={errorOf(rowFieldId("sort_by", index, "direction"))}
            >
              {(control) => (
                <select
                  {...control}
                  value={row.direction}
                  onChange={(event) => {
                    list.replace(index, {
                      ...row,
                      direction: directionFrom(event.currentTarget.value),
                    });
                  }}
                >
                  {SORT_DIRECTIONS.map((direction) => (
                    <option key={direction} value={direction}>
                      {T.sortDirections[direction]}
                    </option>
                  ))}
                </select>
              )}
            </Field>
            <Field
              layout="inline"
              id={rowFieldId("sort_by", index, "numeric")}
              label={T.sortNumeric(index + 1)}
              error={errorOf(rowFieldId("sort_by", index, "numeric"))}
            >
              {(control) => (
                <input
                  {...control}
                  type="checkbox"
                  checked={row.numeric}
                  onChange={(event) => {
                    list.replace(index, { ...row, numeric: event.currentTarget.checked });
                  }}
                />
              )}
            </Field>
            <RemoveRowButton
              groupLabel={T.sortBy}
              row={index + 1}
              onRemove={() => {
                list.remove(index);
              }}
            />
          </li>
        ))}
      </ol>
      <AddRowButton
        id={addButtonId("sort_by")}
        groupId="csv-janitor-sort_by"
        full={list.full}
        onAdd={() => {
          list.add(
            { key: crypto.randomUUID(), column: "", direction: "asc", numeric: false },
            "column",
          );
        }}
      >
        {T.addSortKey}
      </AddRowButton>
    </FieldGroup>
  );
}

function RenameColumns({ rows, max, errorOf, onChange }: RowsProps<RenameColumnRow>): ReactElement {
  const list = useRowList("rename_columns", { rows, onChange, max });
  return (
    <FieldGroup
      id="csv-janitor-rename_columns"
      legend={T.renameColumns}
      description={T.renameColumnsHint(max)}
      error={errorOf(addButtonId("rename_columns"))}
    >
      <ol className={ROW_LIST}>
        {rows.map((row, index) => (
          <li key={row.key} className={ROW_ITEM}>
            <Field
              id={rowFieldId("rename_columns", index, "from")}
              label={T.renameFrom(index + 1)}
              error={errorOf(rowFieldId("rename_columns", index, "from"))}
            >
              {(control) => (
                <input
                  {...control}
                  value={row.from}
                  onChange={(event) => {
                    list.replace(index, { ...row, from: event.currentTarget.value });
                  }}
                />
              )}
            </Field>
            <Field
              id={rowFieldId("rename_columns", index, "to")}
              label={T.renameTo(index + 1)}
              error={errorOf(rowFieldId("rename_columns", index, "to"))}
            >
              {(control) => (
                <input
                  {...control}
                  value={row.to}
                  onChange={(event) => {
                    list.replace(index, { ...row, to: event.currentTarget.value });
                  }}
                />
              )}
            </Field>
            <RemoveRowButton
              groupLabel={T.renameColumns}
              row={index + 1}
              onRemove={() => {
                list.remove(index);
              }}
            />
          </li>
        ))}
      </ol>
      <AddRowButton
        id={addButtonId("rename_columns")}
        groupId="csv-janitor-rename_columns"
        full={list.full}
        onAdd={() => {
          list.add({ key: crypto.randomUUID(), from: "", to: "" }, "from");
        }}
      >
        {T.addRenameColumn}
      </AddRowButton>
    </FieldGroup>
  );
}

interface RowListOptions<Row> {
  readonly rows: readonly Row[];
  readonly onChange: RowsProps<Row>["onChange"];
  readonly max: number;
}

function useRowList<Row>(listField: string, { rows, onChange, max }: RowListOptions<Row>) {
  return {
    full: rows.length >= max,
    add: (row: Row, focusPart: string) => {
      if (rows.length < max) {
        onChange([...rows, row], rowFieldId(listField, rows.length, focusPart));
      }
    },
    replace: (index: number, row: Row) => {
      onChange(
        rows.map((current, position) => (position === index ? row : current)),
        null,
      );
    },
    remove: (index: number) => {
      onChange(
        rows.filter((_, position) => position !== index),
        addButtonId(listField),
      );
    },
  };
}

interface ColumnInputProps {
  readonly id: string;
  readonly row: number;
  readonly value: string;
  readonly error: string | null;
  readonly onChange: (column: string) => void;
}

function ColumnInput({ id, row, value, error, onChange }: ColumnInputProps): ReactElement {
  return (
    <Field id={id} label={T.column(row)} error={error}>
      {(control) => (
        <input
          {...control}
          value={value}
          onChange={(event) => {
            onChange(event.currentTarget.value);
          }}
        />
      )}
    </Field>
  );
}

interface AddRowButtonProps {
  readonly id: string;
  readonly groupId: string;
  readonly full: boolean;
  readonly onAdd: () => void;
  readonly children: string;
}

// aria-disabled em vez de disabled: o botão continua focável e anunciado quando a lista enche.
function AddRowButton({ id, groupId, full, onAdd, children }: AddRowButtonProps): ReactElement {
  return (
    <div>
      <Button
        id={id}
        type="button"
        variant="secondary"
        aria-disabled={full}
        {...(full ? { "aria-describedby": fieldGroupDescriptionId(groupId) } : {})}
        onClick={onAdd}
      >
        {children}
      </Button>
    </div>
  );
}

function RemoveRowButton({
  groupLabel,
  row,
  onRemove,
}: {
  groupLabel: string;
  row: number;
  onRemove: () => void;
}): ReactElement {
  return (
    <div>
      <Button
        type="button"
        variant="tertiary"
        aria-label={`${T.removeRow(row)} (${groupLabel})`}
        onClick={onRemove}
      >
        {T.removeRow(row)}
      </Button>
    </div>
  );
}

/** Lista das linhas de uma regra; cada linha é um poço com os campos dela. */
const ROW_LIST = "flex flex-col gap-4";
const ROW_ITEM = "flex flex-col gap-4 rounded-lg bg-surface-sunken p-4";

function modeFrom(value: string): CaseRuleRow["mode"] {
  return CASE_MODES.find((mode) => mode === value) ?? "lower";
}

function opFrom(value: string): FilterRow["op"] {
  return FILTER_OPS.find((op) => op === value) ?? "eq";
}

function directionFrom(value: string): SortKeyRow["direction"] {
  return SORT_DIRECTIONS.find((direction) => direction === value) ?? "asc";
}

import { useState, type ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { StudioProvider } from '@xmsthc/studio-ui';
import { ImportPicker } from './ImportPicker';
import { DataSourceProvider } from '../app/DataSourceContext';
import { appLabels } from '../app/uiLabels';
import type { StudioDataSource } from '../api/source';
import type { DatasetDetail, ImportResult } from '../api/types';
import { LibraryPage } from '../features/library/LibraryPage';
import { DatasetStartPage } from '../features/i2i/DatasetStartPage';

const mockState = vi.hoisted(() => ({
  dataset: null as unknown,
}));

vi.mock('./AppShell', () => ({
  AppShell: ({ children }: { children: ReactNode }) => <>{children}</>,
}));

vi.mock('./DatasetConfigModal', () => ({
  DatasetConfigModal: () => null,
}));

vi.mock('../app/ProjectWorkspace', () => ({
  ProjectWorkspace: ({ children }: { children: ReactNode }) => <>{children}</>,
}));

vi.mock('../api/hooks', () => ({
  useDatasets: () => ({ data: [], isLoading: false, isError: false }),
  useJobs: () => ({ data: [] }),
  useSchemes: () => ({
    data: {
      default: 'anime_character',
      schemes: [{ id: 'anime_character', label: 'Anime Character' }],
    },
  }),
  useServerStatus: () => ({ data: { running: true } }),
  useDataset: () => ({ data: mockState.dataset, isLoading: false, isError: false }),
}));

function file(name = '01.jpg', type = 'image/jpeg') {
  return new File(['pixels'], name, { type });
}

function controlledPicker() {
  function Harness() {
    const [files, setFiles] = useState<File[]>([]);
    return (
      <>
        <ImportPicker files={files} onChange={setFiles} />
        <output data-testid="file-count">{files.length}</output>
      </>
    );
  }
  render(<Harness />);
}

function renderWithProviders(source: StudioDataSource, route = '/library') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: 0 } } });
  return render(
    <DataSourceProvider source={source}>
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[route]}>
          <StudioProvider labels={appLabels}>
            <Routes>
              <Route path="/library" element={<LibraryPage />} />
              <Route path="/project/:name/start" element={<DatasetStartPage />} />
              <Route path="/project/:name/package" element={<div>package-route</div>} />
            </Routes>
          </StudioProvider>
        </MemoryRouter>
      </QueryClientProvider>
    </DataSourceProvider>,
  );
}

beforeEach(() => {
  mockState.dataset = null;
});

describe('ImportPicker', () => {
  it('renders hidden folder and zip inputs with the expected picker attributes', () => {
    const { container } = render(<ImportPicker files={[]} onChange={vi.fn()} />);
    const [folderInput, zipInput] = Array.from(
      container.querySelectorAll<HTMLInputElement>('input[type="file"]'),
    );

    expect(folderInput).toHaveAttribute('multiple');
    expect(folderInput).toHaveAttribute('webkitdirectory');
    expect(zipInput).toHaveAttribute('accept', '.zip');
    expect(zipInput).not.toHaveAttribute('multiple');
    expect(screen.getByText('尚未选择')).toBeInTheDocument();
  });

  it('triggers the folder and zip inputs from their buttons', async () => {
    const user = userEvent.setup();
    const { container } = render(<ImportPicker files={[]} onChange={vi.fn()} />);
    const [folderInput, zipInput] = Array.from(
      container.querySelectorAll<HTMLInputElement>('input[type="file"]'),
    );
    const folderClick = vi.spyOn(folderInput, 'click').mockImplementation(() => undefined);
    const zipClick = vi.spyOn(zipInput, 'click').mockImplementation(() => undefined);

    await user.click(screen.getByRole('button', { name: '选择文件夹' }));
    expect(folderClick).toHaveBeenCalledOnce();
    expect(zipClick).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: '选择 .zip' }));
    expect(zipClick).toHaveBeenCalledOnce();
  });

  it('emits selected folder files, updates the summary and clears the input value', async () => {
    const user = userEvent.setup();
    controlledPicker();
    const folderInput = document.querySelector<HTMLInputElement>('input[webkitdirectory]')!;
    const picked = [file('01.jpg'), file('01.txt', 'text/plain')];

    await user.upload(folderInput, picked);

    expect(screen.getByTestId('file-count')).toHaveTextContent('2');
    expect(screen.getByText('已选择 2 个文件')).toBeInTheDocument();
    expect(folderInput.value).toBe('');
  });

  it('replaces prior files with one zip and clears the zip input for the next pick', async () => {
    const user = userEvent.setup();
    controlledPicker();
    const folderInput = document.querySelector<HTMLInputElement>('input[webkitdirectory]')!;
    const zipInput = document.querySelector<HTMLInputElement>('input[accept=".zip"]')!;

    await user.upload(folderInput, [file('01.jpg'), file('02.jpg')]);
    expect(screen.getByText('已选择 2 个文件')).toBeInTheDocument();

    await user.upload(zipInput, file('bundle.zip', 'application/zip'));

    expect(screen.getByTestId('file-count')).toHaveTextContent('1');
    expect(screen.getByText('已选择 1 个文件')).toBeInTheDocument();
    expect(zipInput.value).toBe('');
  });

  it('disables both pickers without firing their hidden inputs', async () => {
    const user = userEvent.setup();
    const { container } = render(<ImportPicker files={[]} onChange={vi.fn()} disabled />);
    const inputs = Array.from(container.querySelectorAll<HTMLInputElement>('input[type="file"]'));

    expect(screen.getByRole('button', { name: '选择文件夹' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '选择 .zip' })).toBeDisabled();
    expect(inputs.every((input) => input.disabled)).toBe(true);
    await user.click(screen.getByRole('button', { name: '选择文件夹' }));
    expect(screen.getByText('尚未选择')).toBeInTheDocument();
  });
});

describe('dataset import dialogs', () => {
  it('keeps the Library new-dataset name and trigger while sharing the picker and loading state', async () => {
    const user = userEvent.setup();
    let resolveImport!: (value: ImportResult) => void;
    const pending = new Promise<ImportResult>((resolve) => { resolveImport = resolve; });
    const importDataset = vi.fn(() => pending);
    const source = { importDataset } as unknown as StudioDataSource;
    renderWithProviders(source);

    await user.click(screen.getByRole('button', { name: '导入 kohya' }));
    const dialog = await screen.findByRole('dialog');
    const [folderInput] = Array.from(dialog.querySelectorAll<HTMLInputElement>('input[type="file"]'));
    const picked = [file('01.jpg'), file('01.txt', 'text/plain')];
    await user.upload(folderInput, picked);
    await user.type(within(dialog).getByLabelText('数据集名'), '  miku_import  ');
    await user.type(within(dialog).getByLabelText('触发词'), '  miku  ');

    expect(within(dialog).getByText('已选择 2 个文件')).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: '导入' }));

    expect(importDataset).toHaveBeenCalledWith(picked, 'miku_import', 'miku', '');
    expect(within(dialog).getByRole('button', { name: '导入中…' })).toBeDisabled();
    expect(within(dialog).getByRole('button', { name: '取消' })).toBeDisabled();
    resolveImport({ name: 'miku_import', imported: 2, captioned: 2 });

    expect(await screen.findByText('已导入「miku_import」：2 张')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('closes the Library picker on cancel and keeps the modal open with a failure toast', async () => {
    const user = userEvent.setup();
    const importDataset = vi.fn(async () => {
      throw new Error('坏 zip');
    });
    const source = { importDataset } as unknown as StudioDataSource;
    renderWithProviders(source);

    await user.click(screen.getByRole('button', { name: '导入 kohya' }));
    let dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: '取消' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(importDataset).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: '导入 kohya' }));
    dialog = await screen.findByRole('dialog');
    const [, zipInput] = Array.from(dialog.querySelectorAll<HTMLInputElement>('input[type="file"]'));
    await user.upload(zipInput, file('broken.zip', 'application/zip'));
    await user.click(within(dialog).getByRole('button', { name: '导入' }));

    expect(await screen.findByText('坏 zip')).toBeInTheDocument();
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  it('imports a zip into the current DatasetStart dataset with its trigger prefilled', async () => {
    const user = userEvent.setup();
    const detail: DatasetDetail = {
      name: 'fresh',
      type: 't2i',
      items: [],
      trigger: 'miku',
      scheme: 'anime_character',
      built: false,
      has_raw: true,
    };
    mockState.dataset = detail;
    const importIntoDataset = vi.fn(async () => ({ name: 'fresh', imported: 3, captioned: 2 }));
    const source = { importIntoDataset } as unknown as StudioDataSource;
    renderWithProviders(source, '/project/fresh/start');

    await user.click(await screen.findByRole('button', { name: '导入图片' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByLabelText('触发词')).toHaveValue('miku');
    const [, zipInput] = Array.from(dialog.querySelectorAll<HTMLInputElement>('input[type="file"]'));
    const picked = file('bundle.zip', 'application/zip');
    await user.upload(zipInput, picked);
    await user.clear(within(dialog).getByLabelText('触发词'));
    await user.type(within(dialog).getByLabelText('触发词'), '  a2r  ');
    await user.click(within(dialog).getByRole('button', { name: '导入并组装' }));

    expect(importIntoDataset).toHaveBeenCalledWith('fresh', [picked], 'a2r');
    expect(await screen.findByText('已导入 3 张，数据集已组装')).toBeInTheDocument();
    expect(await screen.findByText('package-route')).toBeInTheDocument();
  });
});

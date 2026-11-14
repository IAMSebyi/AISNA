import { useEffect, useId, useRef, useState } from 'react';
import { searchStocks } from '../services/stocksApi';

const SEARCH_DEBOUNCE_MS = 180;

export default function StockAutocompleteInput({
  value,
  onChange,
  onSelect,
  onSuggestionsChange,
  placeholder = 'Ticker or company name (e.g. AAPL, Apple)',
  className = '',
  wrapperClassName = 'relative',
  ariaLabel,
  id,
  name,
  autoFocus = false,
  required = false,
  disabled = false,
  maxLength = 64,
  leadingIcon = null,
  trailingSlot = null,
}) {
  const generatedId = useId();
  const listboxId = `${generatedId}-stock-autocomplete-list`;
  const [suggestions, setSuggestions] = useState([]);
  const [isOpen, setIsOpen] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [hasCompletedSearch, setHasCompletedSearch] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);

  const debounceTimerRef = useRef(null);
  const abortControllerRef = useRef(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (debounceTimerRef.current) {
        clearTimeout(debounceTimerRef.current);
      }
      abortControllerRef.current?.abort();
    };
  }, []);

  const clearPendingSearch = () => {
    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = null;
    }
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;
  };

  const selectSuggestion = (item) => {
    clearPendingSearch();
    setIsOpen(false);
    setHasCompletedSearch(false);
    setActiveIndex(-1);
    setIsLoading(false);
    onChange?.(item.symbol);
    onSuggestionsChange?.(suggestions);
    onSelect?.(item);
  };

  const handleInputChange = (event) => {
    const nextValue = event.target.value;
    onChange?.(nextValue);
    clearPendingSearch();
    setHasCompletedSearch(false);

    const trimmed = nextValue.trim();
    if (!trimmed) {
      setSuggestions([]);
      setIsOpen(false);
      setActiveIndex(-1);
      setIsLoading(false);
      onSuggestionsChange?.([]);
      return;
    }

    debounceTimerRef.current = setTimeout(() => {
      const controller = new AbortController();
      abortControllerRef.current = controller;
      setIsLoading(true);

      searchStocks(trimmed, { limit: 8, live: true, signal: controller.signal })
        .then((results) => {
          if (!mountedRef.current || controller.signal.aborted) {
            return;
          }
          const normalized = Array.isArray(results) ? results : [];
          setSuggestions(normalized);
          onSuggestionsChange?.(normalized);
          setActiveIndex(normalized.length > 0 ? 0 : -1);
          setHasCompletedSearch(trimmed.length >= 2);
          setIsOpen(normalized.length > 0 || trimmed.length >= 2);
        })
        .catch(() => {
          if (!mountedRef.current || controller.signal.aborted) {
            return;
          }
          setSuggestions([]);
          onSuggestionsChange?.([]);
          setHasCompletedSearch(false);
          setIsOpen(false);
          setActiveIndex(-1);
        })
        .finally(() => {
          if (!mountedRef.current || controller.signal.aborted) {
            return;
          }
          setIsLoading(false);
        });
    }, SEARCH_DEBOUNCE_MS);
  };

  const handleKeyDown = (event) => {
    if (!isOpen || suggestions.length === 0) {
      return;
    }

    if (event.key === 'ArrowDown') {
      event.preventDefault();
      setActiveIndex((prev) => (prev + 1) % suggestions.length);
      return;
    }

    if (event.key === 'ArrowUp') {
      event.preventDefault();
      setActiveIndex((prev) => (prev <= 0 ? suggestions.length - 1 : prev - 1));
      return;
    }

    if (event.key === 'Escape') {
      event.preventDefault();
      setIsOpen(false);
      setActiveIndex(-1);
      return;
    }

    if (event.key === 'Enter' && activeIndex >= 0 && suggestions[activeIndex]) {
      event.preventDefault();
      selectSuggestion(suggestions[activeIndex]);
    }
  };

  const handleFocus = () => {
    if ((suggestions.length > 0 || hasCompletedSearch) && String(value ?? '').trim()) {
      setIsOpen(true);
    }
  };

  const handleBlur = () => {
    setIsOpen(false);
    setActiveIndex(-1);
  };

  const activeOptionId =
    isOpen && activeIndex >= 0 && suggestions[activeIndex]
      ? `${listboxId}-option-${suggestions[activeIndex].symbol}`
      : undefined;

  return (
    <div className={wrapperClassName}>
      {leadingIcon}
      <input
        id={id}
        name={name}
        type="text"
        role="combobox"
        aria-label={ariaLabel}
        aria-autocomplete="list"
        aria-expanded={isOpen}
        aria-controls={listboxId}
        aria-activedescendant={activeOptionId}
        autoComplete="off"
        spellCheck={false}
        autoFocus={autoFocus}
        required={required}
        disabled={disabled}
        maxLength={maxLength}
        value={value}
        onChange={handleInputChange}
        onKeyDown={handleKeyDown}
        onFocus={handleFocus}
        onBlur={handleBlur}
        placeholder={placeholder}
        className={className}
      />
      {trailingSlot ?? (isLoading ? (
        <div className="pointer-events-none absolute inset-y-0 right-3 flex items-center">
          <span className="material-symbols-outlined animate-spin text-sm text-outline">sync</span>
        </div>
      ) : null)}

      {isOpen && !isLoading && hasCompletedSearch && suggestions.length === 0 && String(value ?? '').trim().length >= 2 && (
        <div
          role="status"
          className="absolute left-0 right-0 top-full z-50 mt-1.5 rounded-lg border border-outline-variant/40 bg-surface-container-high px-3 py-2.5 text-left text-xs text-on-surface-variant shadow-2xl"
        >
          No public ticker found for{' '}
          <span className="font-data-mono text-on-surface">{String(value ?? '').trim()}</span>
          . Try searching by full company name or ticker symbol (private companies are not listed).
        </div>
      )}

      {isOpen && suggestions.length > 0 && (
        <ul
          id={listboxId}
          role="listbox"
          className="absolute left-0 right-0 top-full z-50 mt-1.5 max-h-72 overflow-y-auto rounded-lg border border-outline-variant/40 bg-surface-container-high py-1 shadow-2xl"
        >
          {suggestions.map((item, idx) => {
            const isHighlighted = idx === activeIndex;
            const aliasPreview = Array.isArray(item.aliases) && item.aliases.length > 0
              ? item.aliases.slice(0, 2).join(', ')
              : '';
            return (
              <li
                key={item.symbol}
                id={`${listboxId}-option-${item.symbol}`}
                role="option"
                aria-selected={isHighlighted}
                onMouseEnter={() => setActiveIndex(idx)}
                onMouseDown={(event) => {
                  event.preventDefault();
                  selectSuggestion(item);
                }}
                className={`flex cursor-pointer items-center justify-between gap-3 px-3 py-2 text-left transition-colors ${
                  isHighlighted
                    ? 'bg-primary/15 text-on-surface'
                    : 'text-on-surface-variant hover:bg-surface-container-highest/80'
                }`}
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="font-data-mono text-xs font-bold text-primary">
                      {item.symbol}
                    </span>
                    <span className="truncate text-xs font-medium text-on-surface">
                      {item.name}
                    </span>
                  </div>
                  {aliasPreview && (
                    <div className="truncate text-[10px] text-outline">
                      Also: {aliasPreview}
                    </div>
                  )}
                </div>
                <div className="flex shrink-0 items-center gap-1.5 text-[10px] font-data-mono text-outline">
                  {item.sector && (
                    <span className="rounded border border-outline-variant/30 bg-surface-container-highest px-1.5 py-0.5 text-on-surface-variant">
                      {item.sector}
                    </span>
                  )}
                  {item.exchange && <span>{item.exchange}</span>}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

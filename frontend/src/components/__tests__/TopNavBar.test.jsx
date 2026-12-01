import { describe, it, expect, beforeEach } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import TopNavBar from '../TopNavBar';

function PathDisplay() {
  const location = useLocation();
  return <div data-testid="path-display">{location.pathname}</div>;
}

function renderNav(initialEntry = '/dashboard') {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <TopNavBar />
      <main data-testid="outside-area">Outside Content</main>
      <PathDisplay />
      <Routes>
        <Route path="*" element={null} />
      </Routes>
    </MemoryRouter>,
  );
}

describe('TopNavBar responsive navigation', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it('renders desktop navigation without horizontal overflow scrollbar classes', () => {
    renderNav();
    const primaryNav = screen.getByRole('navigation', { name: 'Primary navigation' });
    expect(primaryNav.className).not.toContain('overflow-x-auto');
    expect(primaryNav.className).toContain('hidden');
    expect(primaryNav.className).toContain('lg:flex');
    expect(within(primaryNav).getAllByRole('link')).toHaveLength(6);
  });

  it('opens and closes the hamburger menu and navigates when selecting an item', () => {
    renderNav('/dashboard');

    const toggleButton = screen.getByRole('button', { name: 'Open navigation menu' });
    expect(toggleButton).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('navigation', { name: 'Mobile navigation' })).not.toBeInTheDocument();

    fireEvent.click(toggleButton);
    expect(toggleButton).toHaveAttribute('aria-expanded', 'true');

    const mobileNav = screen.getByRole('navigation', { name: 'Mobile navigation' });
    expect(within(mobileNav).getAllByRole('link')).toHaveLength(6);

    fireEvent.click(within(mobileNav).getByRole('link', { name: 'Screener' }));
    expect(screen.getByTestId('path-display')).toHaveTextContent('/screener');
    expect(screen.queryByRole('navigation', { name: 'Mobile navigation' })).not.toBeInTheDocument();
  });

  it('closes the mobile menu on Escape and outside click, and stays mutually exclusive with profile menu', () => {
    renderNav('/dashboard');

    const toggleButton = screen.getByRole('button', { name: 'Open navigation menu' });
    const profileButton = screen.getByRole('button', { name: 'Open profile menu' });

    // Open mobile menu, then close via Escape
    fireEvent.click(toggleButton);
    expect(screen.getByRole('navigation', { name: 'Mobile navigation' })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('navigation', { name: 'Mobile navigation' })).not.toBeInTheDocument();

    // Open mobile menu, then close via outside click
    fireEvent.click(toggleButton);
    expect(screen.getByRole('navigation', { name: 'Mobile navigation' })).toBeInTheDocument();
    fireEvent.mouseDown(screen.getByTestId('outside-area'));
    expect(screen.queryByRole('navigation', { name: 'Mobile navigation' })).not.toBeInTheDocument();

    // Opening profile menu closes mobile menu and vice-versa
    fireEvent.click(toggleButton);
    expect(screen.getByRole('navigation', { name: 'Mobile navigation' })).toBeInTheDocument();
    fireEvent.click(profileButton);
    expect(screen.queryByRole('navigation', { name: 'Mobile navigation' })).not.toBeInTheDocument();
    expect(profileButton).toHaveAttribute('aria-expanded', 'true');
  });
});

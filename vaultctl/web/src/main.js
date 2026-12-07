import './app.css';
import { mount } from 'svelte';
import App from './App.svelte';
import { applyTheme, initialTheme } from './lib/theme.js';

// Apply the saved theme before mount so the very first paint is correct.
applyTheme(initialTheme());

const target = document.getElementById('app');
if (!target) throw new Error('missing #app mount point');

export default mount(App, { target });

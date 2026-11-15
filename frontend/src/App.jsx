import { BrowserRouter as Router, Routes, Route } from 'react-router-dom';
import TopNavBar from './components/TopNavBar';
import Landing from './pages/Landing';
import Terminal from './pages/Terminal';
import Analysis from './pages/Analysis';
import Screener from './pages/Screener';
import Favorites from './pages/Favorites';
import Portfolio from './pages/Portfolio';
import Billing from './pages/Billing';
import Settings from './pages/Settings';

function App() {
  return (
    <Router>
      <div className="bg-background text-on-background min-h-screen flex flex-col font-body-md dark">
        <main className="flex-1 flex flex-col min-h-screen relative overflow-hidden">
          <TopNavBar />
          <div className="flex-1 p-margin-mobile md:p-margin-desktop overflow-y-auto pb-24">
            <Routes>
              <Route path="/" element={<Landing />} />
              <Route path="/landing" element={<Landing />} />
              <Route path="/dashboard" element={<Terminal />} />
              <Route path="/terminal" element={<Terminal />} />
              <Route path="/analysis" element={<Analysis />} />
              <Route path="/screener" element={<Screener />} />
              <Route path="/favorites" element={<Favorites />} />
              <Route path="/portfolio" element={<Portfolio />} />
              <Route path="/billing" element={<Billing />} />
              <Route path="/pricing" element={<Billing />} />
              <Route path="/profile" element={<Settings />} />
              <Route path="/settings" element={<Settings />} />
            </Routes>
          </div>
        </main>
      </div>
    </Router>
  );
}

export default App;

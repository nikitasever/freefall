import {createRoot} from 'react-dom/client';import {useState} from 'react';
function App(){const [count,setCount]=useState(0);return <main><p>Задачи на сегодня</p><h1>Завершено: {count}</h1><button onClick={()=>setCount(count+1)}>Завершить задачу</button></main>}
createRoot(document.getElementById('root')!).render(<App/>);